// Everything the stats API needs on Azure, in one resource group.
// Deployed by infra/deploy.ps1 (see docs/AZURE.md); never create these by hand in the portal.
//
//   Log Analytics workspace  the app's logs (Container Apps sends them here)
//   Storage account          private blob containers: the SQLite database, and /agent
//                            conversations (deleted after 30 days); a table for the site's user
//                            accounts (password hashes only, api/accounts.py)
//   Container Registry       our Docker images
//   Managed identity         the app's own Azure identity: it may pull images, read the
//                            database, write conversations and the accounts table, nothing
//                            else. No passwords or keys are stored.
//   Container Apps env + app runs the image, HTTPS address, scales to zero when idle
//   Deploy identity          what GitHub Actions signs in as (OIDC, no stored password) to
//                            push a new image and switch the app to it, nothing else
//
// The first run has deployApp=false: the registry is still empty, so the script pushes the
// image and uploads the database first, then runs this file again with deployApp=true.

@description('Azure region for every resource.')
param location string = resourceGroup().location

@description('Short name used in resource names.')
param appName string = 'stats'

@description('false on the first run (creates storage and registry only), true to run the app.')
param deployApp bool = true

@description('Image tag to run, e.g. the git commit.')
param imageTag string = 'latest'

@description('Object id of the person running the deploy: may upload the database.')
param deployerPrincipalId string

@description('GitHub repository whose main branch may deploy (.github/workflows/deploy.yml).')
param githubRepo string = 'greenpainog/Sports_stats_analysis'

@secure()
@description('OpenAI API key for /ask and /agent.')
param openAiApiKey string = ''

@secure()
@description('Key every request must send in the X-API-Key header.')
param appApiKey string = ''

// Globally unique names: the same resource group always gives the same suffix.
var suffix = uniqueString(resourceGroup().id)
var storageName = take('${appName}data${suffix}', 24)
var registryName = take('${appName}acr${suffix}', 50)
var databaseContainer = 'data'
var databaseBlob = 'sports_analytics.db'
var conversationsContainer = 'conversations'
var conversationDays = 30
var accountsTableName = 'accounts'

// Built-in Azure role ids (the same in every subscription).
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  blobReader: '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
  blobContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  tableContributor: '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
  acrPush: '8311e382-0749-4cb8-b61a-304f252e45ec'
  containerAppsContributor: '358470bc-b998-42bd-ab17-a7e34c199c0f'
  managedIdentityOperator: 'f1a07417-d97a-45cb-824c-7a7467783830'
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${appName}-logs'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    workspaceCapping: { dailyQuotaGb: json('0.2') } // a runaway log loop can't cost much
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    allowBlobPublicAccess: false // the database is never public
    allowSharedKeyAccess: false // only Microsoft Entra sign-in (the app's identity, az login)
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource dataContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: databaseContainer
  properties: { publicAccess: 'None' }
}

resource conversations 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: conversationsContainer
  properties: { publicAccess: 'None' }
}

resource tableService 'Microsoft.Storage/storageAccounts/tableServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

// The site's user accounts and their sign-in sessions. Kept apart from the database, which
// each daily upload replaces.
resource accountsTable 'Microsoft.Storage/storageAccounts/tableServices/tables@2023-05-01' = {
  parent: tableService
  name: accountsTableName
}

// Old conversations delete themselves: nobody follows up a month later, and they hold questions.
resource cleanup 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          name: 'delete-old-conversations'
          enabled: true
          type: 'Lifecycle'
          definition: {
            filters: { blobTypes: ['blockBlob'], prefixMatch: ['${conversationsContainer}/'] }
            actions: { baseBlob: { delete: { daysAfterModificationGreaterThan: conversationDays } } }
          }
        }
      ]
    }
  }
}

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: registryName
  location: location
  sku: { name: 'Standard' } // free for 12 months on a new account
  properties: { adminUserEnabled: false } // no registry password: identities only
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${appName}-identity'
  location: location
}

resource appPullsImages 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, identity.id, roles.acrPull)
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource appReadsDatabase 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, roles.blobReader)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobReader)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// Write access to the conversations container only: the database stays read-only for the app.
resource appWritesConversations 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(conversations.id, identity.id, roles.blobContributor)
  scope: conversations
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobContributor)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// The app signs people up and in: the accounts table only.
resource appWritesAccounts 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(accountsTable.id, identity.id, roles.tableContributor)
  scope: accountsTable
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.tableContributor)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// The owner creates the admin account from the PC (python -m scripts.create_admin --azure).
resource deployerManagesAccounts 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(accountsTable.id, deployerPrincipalId, roles.tableContributor)
  scope: accountsTable
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.tableContributor)
    principalId: deployerPrincipalId
    principalType: 'User'
  }
}

resource deployerUploadsDatabase 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, deployerPrincipalId, roles.blobContributor)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobContributor)
    principalId: deployerPrincipalId
    principalType: 'User'
  }
}

// GitHub Actions signs in as this identity. Azure trusts GitHub's short-lived token only
// when it was issued to a run on this repository's main branch: pull requests, forks and
// other repositories can't use it. Its roles are below; it has none on the resource group,
// so it can't change this rule or give itself more.
resource deployIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${appName}-github-deploy'
  location: location
}

resource githubMainBranch 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: deployIdentity
  name: 'github-main'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: 'repo:${githubRepo}:ref:refs/heads/main'
    audiences: ['api://AzureADTokenExchange']
  }
}

resource deployPushesImages 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, deployIdentity.id, roles.acrPush)
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPush)
    principalId: deployIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// Azure checks this when an app that runs as `identity` is updated.
resource deployAssignsAppIdentity 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(identity.id, deployIdentity.id, roles.managedIdentityOperator)
  scope: identity
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.managedIdentityOperator)
    principalId: deployIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = if (deployApp) {
  name: '${appName}-env'
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

resource app 'Microsoft.App/containerApps@2024-03-01' = if (deployApp) {
  name: '${appName}-api'
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    managedEnvironmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        allowInsecure: false // HTTPS only
      }
      registries: [
        { server: registry.properties.loginServer, identity: identity.id }
      ]
      secrets: [
        { name: 'openai-api-key', value: openAiApiKey }
        { name: 'app-api-key', value: appApiKey }
      ]
    }
    template: {
      containers: [
        {
          name: 'api'
          image: '${registry.properties.loginServer}/${appName}-api:${imageTag}'
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'SPORTS_DB_BLOB_URL', value: '${storage.properties.primaryEndpoints.blob}${databaseContainer}/${databaseBlob}' }
            { name: 'SPORTS_CONVERSATIONS_URL', value: '${storage.properties.primaryEndpoints.blob}${conversationsContainer}' }
            { name: 'SPORTS_ACCOUNTS_URL', value: '${storage.properties.primaryEndpoints.table}${accountsTableName}' }
            { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId } // which identity to sign in as
            { name: 'OPENAI_API_KEY', secretRef: 'openai-api-key' }
            { name: 'SPORTS_API_KEY', secretRef: 'app-api-key' }
          ]
          probes: [
            {
              // The app answers only after the database download, so allow up to ~2 minutes.
              type: 'Startup'
              httpGet: { path: '/health', port: 8000 }
              initialDelaySeconds: 10
              periodSeconds: 10
              failureThreshold: 10
            }
          ]
        }
      ]
      scale: {
        minReplicas: 0 // no requests, no running container, (almost) no cost
        maxReplicas: 1 // one copy is plenty, and caps the cost
      }
    }
  }
  dependsOn: [appPullsImages, appReadsDatabase, appWritesConversations, appWritesAccounts]
}

// Only this app: the deploy identity can switch its image, not touch other resources.
resource deployUpdatesApp 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployApp) {
  name: guid(resourceId('Microsoft.App/containerApps', '${appName}-api'), deployIdentity.id, roles.containerAppsContributor)
  scope: app
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.containerAppsContributor)
    principalId: deployIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

output registryName string = registry.name
output registryServer string = registry.properties.loginServer
output storageAccount string = storage.name
output databaseContainer string = databaseContainer
output databaseBlob string = databaseBlob
// For the GitHub repository secrets (identifiers, not passwords: see docs/AZURE.md).
output deployClientId string = deployIdentity.properties.clientId
output tenantId string = subscription().tenantId
output subscriptionId string = subscription().subscriptionId
output appUrl string = deployApp ? 'https://${app!.properties.configuration.ingress.fqdn}' : ''
