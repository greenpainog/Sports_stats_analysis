<!-- /admin, the admin's Accounts page: every account with its plan (tokens per week or month) and this
     period's use. The admin changes a plan, sets a new password (there's no reset by email: tell the
     person yourself) or deletes an account. The API checks it's the owner (api/main.py require_admin). -->
<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { changeAccount, getAccounts } from '../lib/api.js'
import { planText, renewDay } from '../lib/account.js'
import { session } from '../lib/session.js'

const list = ref([])
const error = ref(null)
const notice = ref(null)
const loading = ref(false)
const edits = reactive({})      // email -> { period, tokens }
const passwords = reactive({})  // email -> the new password being typed (shown only while open)

function keepEdits(accounts) {
  for (const account of accounts) {
    if (account.plan) edits[account.email] = { period: account.plan.period, tokens: account.plan.tokens }
  }
  list.value = accounts
}

async function load() {
  loading.value = true
  const { accounts, error: problem } = await getAccounts()
  loading.value = false
  error.value = problem ?? null
  if (accounts) keepEdits(accounts)
}

async function act(action, body, done) {
  notice.value = null
  const { accounts, error: problem } = await changeAccount(action, body)
  if (problem) {
    error.value = problem
    return
  }
  error.value = null
  keepEdits(accounts)
  notice.value = done
}

function savePlan(email) {
  const { period, tokens } = edits[email]
  act('plan', { email, period, tokens: Number(tokens) }, `Saved ${email}'s plan.`)
}

async function setPassword(email) {
  await act('password', { email, password: passwords[email] }, `${email} has a new password: tell them yourself.`)
  if (!error.value) delete passwords[email]
}

function remove(email) {
  if (!window.confirm(`Delete ${email}'s account? This can't be undone.`)) return
  act('delete', { email }, `Deleted ${email}.`)
}

const created = (iso) => (iso ? iso.slice(0, 10) : '')

onMounted(load)
watch(() => session.account?.email, load)
</script>

<template>
  <div class="admin">
    <h1>Accounts</h1>
    <p class="muted">Plans are LLM tokens per calendar week (from Monday) or month, renewing at midnight UTC.
      A search uses roughly 2,000–15,000 tokens.</p>

    <p v-if="error" class="error card" role="alert">{{ error }}</p>
    <p v-if="notice" class="notice card" role="status">{{ notice }}</p>
    <p v-if="loading && !list.length" class="muted">Loading…</p>

    <div v-if="list.length" class="card table-wrap">
      <table>
        <thead>
          <tr><th>Account</th><th>Plan</th><th>This period</th><th>Joined</th><th /></tr>
        </thead>
        <tbody>
          <tr v-for="account in list" :key="account.email">
            <td>
              <div class="email">{{ account.email }}</div>
              <div class="muted small">{{ account.role === 'admin' ? 'Admin' : 'User' }}</div>
            </td>
            <td>
              <span v-if="!account.plan" class="muted">Unlimited</span>
              <form v-else class="plan" @submit.prevent="savePlan(account.email)">
                <input v-model.number="edits[account.email].tokens" type="number" min="0" max="100000000" step="1000"
                       :aria-label="`${account.email}'s tokens per period`" />
                <select v-model="edits[account.email].period" :aria-label="`${account.email}'s period`">
                  <option value="week">a week</option>
                  <option value="month">a month</option>
                </select>
                <button type="submit">Save</button>
              </form>
            </td>
            <td class="small">
              <template v-if="account.plan">
                {{ planText(account.plan) }}<br>
                <span class="muted">renews {{ renewDay(account.plan.resets_at) }}</span>
              </template>
            </td>
            <td class="small muted">{{ created(account.created_at) }}</td>
            <td class="actions">
              <form v-if="account.email in passwords" class="plan" @submit.prevent="setPassword(account.email)">
                <input v-model="passwords[account.email]" type="password" autocomplete="new-password" minlength="10"
                       maxlength="128" placeholder="New password" :aria-label="`New password for ${account.email}`" />
                <button type="submit">Set</button>
                <button type="button" class="quiet" @click="delete passwords[account.email]">Cancel</button>
              </form>
              <template v-else>
                <button type="button" class="quiet" @click="passwords[account.email] = ''">New password</button>
                <button v-if="account.role !== 'admin'" type="button" class="quiet danger"
                        @click="remove(account.email)">Delete</button>
              </template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.admin { display: flex; flex-direction: column; gap: 14px; }
.admin > p { margin: 0; }
.error { color: var(--loss); padding: 10px 14px; }
.notice { padding: 10px 14px; }
.table-wrap { overflow-x: auto; padding: 4px 0; }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th { text-align: left; font-size: 12px; color: var(--muted); font-weight: 600; padding: 8px 12px; }
td { padding: 10px 12px; border-top: 1px solid var(--border); vertical-align: middle; }
.email { font-weight: 600; overflow-wrap: anywhere; }
.small { font-size: 12px; }
.plan { display: flex; align-items: center; gap: 6px; }
td.small.muted { white-space: nowrap; }
input, select {
  padding: 5px 8px; border: 1px solid var(--border); border-radius: 8px;
  background: var(--surface); color: var(--text); font: inherit; font-size: 13px;
}
input[type='number'] { width: 110px; }
input[type='password'] { width: 150px; }
button {
  padding: 5px 12px; border-radius: 999px; border: 1px solid var(--accent); background: var(--accent);
  color: var(--surface); font: inherit; font-size: 13px; font-weight: 600; cursor: pointer;
}
button.quiet { background: none; color: var(--text); border-color: var(--border); font-weight: 500; }
button.danger { color: var(--loss); }
.actions { white-space: nowrap; }
.actions > button + button { margin-left: 6px; }
</style>
