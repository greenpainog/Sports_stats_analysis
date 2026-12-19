<!-- The header's top-right corner: "Sign in" opens the pop-up (AccountPopup.vue); once signed in,
     the account's email, with a small menu: the tokens left this period (or, for the admin, a link to
     the Accounts page) and Sign out. Hidden where accounts are switched off. -->
<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import { accountNote, openAccount } from '../lib/account.js'
import { session, signOutNow } from '../lib/session.js'

const open = ref(false)
const root = ref(null)

function outside(event) {
  if (open.value && root.value && !root.value.contains(event.target)) open.value = false
}

async function signOut() {
  open.value = false
  await signOutNow()
}

onMounted(() => document.addEventListener('click', outside))
onBeforeUnmount(() => document.removeEventListener('click', outside))
</script>

<template>
  <div v-if="session.accounts" ref="root" class="account">
    <button v-if="!session.account" type="button" class="pill" @click="openAccount('sign-in')">
      Sign in <AppIcon name="user" :size="18" />
    </button>
    <template v-else>
      <button type="button" class="pill" :aria-expanded="open" aria-haspopup="menu" @click="open = !open">
        <span class="email">{{ session.account.email }}</span> <AppIcon name="user" :size="18" />
      </button>
      <div v-if="open" class="menu card" role="menu" @keydown.esc="open = false">
        <p class="who">{{ session.account.email }}</p>
        <p class="note">{{ accountNote(session.account) }}</p>
        <RouterLink v-if="session.account.role === 'admin'" to="/admin" class="item" role="menuitem"
                    @click="open = false">Accounts</RouterLink>
        <button type="button" class="item" role="menuitem" @click="signOut">Sign out</button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.account { position: relative; }
.pill {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 16px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface);
  color: var(--text);
  font: inherit;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}
.pill:hover { background: var(--surface-2); }
.email { max-width: 180px; overflow: hidden; text-overflow: ellipsis; }
.menu {
  position: absolute;
  right: 0;
  top: calc(100% + 6px);
  z-index: 40;
  min-width: 220px;
  padding: 12px;
}
.who { margin: 0; font-weight: 600; overflow-wrap: anywhere; }
.note { margin: 2px 0 10px; font-size: 13px; color: var(--muted); }
.item {
  display: block;
  box-sizing: border-box;
  text-decoration: none;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: 8px;
  background: none;
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.item:hover { background: var(--surface-2); }

@media (max-width: 860px) {
  .pill { padding: 6px 12px; }
  .email { max-width: 110px; }
}
</style>
