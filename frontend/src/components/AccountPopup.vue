<!-- The Sign in / Sign up pop-up, opened from the header's Sign in button (lib/account.js). Email and
     password only. The password goes to the API once, which keeps only a hash of it (api/accounts.py),
     and the browser gets a cookie its scripts can't read. Esc, ✕ or a click outside closes it. -->
<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import { MIN_PASSWORD, checkAccountForm, closeAccount, popup } from '../lib/account.js'
import { accountWith } from '../lib/session.js'

const email = ref('')
const password = ref('')
const confirm = ref('')
const error = ref(null)
const busy = ref(false)
const first = ref(null)

const signingUp = computed(() => popup.mode === 'sign-up')
const title = computed(() => (signingUp.value ? 'Sign up' : 'Sign in'))
const problem = computed(() => checkAccountForm(popup.mode, {
  email: email.value, password: password.value, confirm: confirm.value,
}))

watch(() => popup.mode, async (mode) => {
  error.value = null
  password.value = ''
  confirm.value = ''
  if (mode) {
    await nextTick()
    first.value?.focus()
  }
})

function switchTo(mode) {
  popup.mode = mode
}

function close() {
  if (!busy.value) closeAccount()
}

async function submit() {
  if (problem.value) {
    error.value = problem.value
    return
  }
  busy.value = true
  error.value = await accountWith(popup.mode, email.value.trim(), password.value)
  busy.value = false
  if (error.value) return
  const after = popup.after
  password.value = ''
  confirm.value = ''
  closeAccount()
  after?.()
}
</script>

<template>
  <div v-if="popup.mode" class="overlay" @click.self="close" @keydown.esc="close">
    <section class="popup" role="dialog" aria-modal="true" aria-labelledby="account-title">
      <button type="button" class="close" aria-label="Close" @click="close"><AppIcon name="close" :size="18" /></button>
      <h2 id="account-title">{{ title }}</h2>

      <form novalidate @submit.prevent="submit">
        <label>
          <span>Your email</span>
          <input ref="first" v-model="email" type="email" autocomplete="email" maxlength="254" required />
        </label>
        <label>
          <span>Password</span>
          <input v-model="password" type="password" maxlength="128" required
                 :autocomplete="signingUp ? 'new-password' : 'current-password'" />
        </label>
        <label v-if="signingUp">
          <span>Confirm password</span>
          <input v-model="confirm" type="password" autocomplete="new-password" maxlength="128" required />
        </label>
        <p v-if="signingUp" class="hint">At least {{ MIN_PASSWORD }} characters.</p>

        <p v-if="error" class="error" role="alert">{{ error }}</p>

        <button type="submit" class="go" :class="{ ready: !problem }" :disabled="busy">
          <span>{{ busy ? (signingUp ? 'Signing up…' : 'Signing in…') : title }}</span>
          <span class="arrow"><AppIcon name="arrow" :size="16" /></span>
        </button>
      </form>

      <p v-if="signingUp" class="privacy">
        New accounts get a free weekly search allowance. We keep your email and a one-way hash of your
        password (never the password itself), only to sign you in and count your searches. Nothing is shared or sold. To have your account deleted, ask the
        site owner.
      </p>

      <p class="switch">
        <template v-if="signingUp">
          Already have an account? <button type="button" class="link" @click="switchTo('sign-in')">Sign in</button>
        </template>
        <template v-else>
          You don't have an account? <button type="button" class="link" @click="switchTo('sign-up')">Sign up</button>
        </template>
      </p>
    </section>
  </div>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 50;
  display: grid;
  place-items: center;
  padding: 16px;
  background: rgb(0 0 0 / 0.45);
}
.popup {
  position: relative;
  width: min(360px, 100%);
  padding: 28px 30px 22px;
  border-radius: 6px;
  background: var(--surface);
  color: var(--text);
  box-shadow: 0 12px 40px rgb(0 0 0 / 0.3);
  animation: pop 0.18s ease-out;
}
@keyframes pop {
  from { opacity: 0; transform: translateY(12px) scale(0.97); }
  to { opacity: 1; transform: none; }
}
h2 { margin: 0 0 18px; text-align: center; color: var(--accent); font-size: 20px; font-weight: 600; }
.close {
  position: absolute; top: 10px; right: 10px; display: flex; padding: 6px;
  border: 0; border-radius: 8px; background: none; color: var(--muted); cursor: pointer;
}
.close:hover { background: var(--surface-2); }
form { display: flex; flex-direction: column; gap: 14px; }
label { display: flex; flex-direction: column; gap: 2px; }
label span { font-size: 11px; color: var(--muted); }
input {
  padding: 6px 0;
  border: 0;
  border-bottom: 1px solid var(--border);
  background: transparent;
  color: var(--text);
  font: inherit;
  font-size: 15px;
  outline: none;
}
input:focus { border-bottom-color: var(--accent); }
.hint { margin: -6px 0 0; font-size: 12px; color: var(--muted); }
.error { margin: 0; font-size: 13px; color: var(--loss); }
.go {
  align-self: center;
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 10px;
  padding: 4px 4px 4px 34px;
  border: 0;
  border-radius: 999px;
  background: var(--disabled);
  color: var(--on-brand);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  cursor: pointer;
  transition: background 0.15s;
}
.go span:first-child { min-width: 70px; text-align: center; }
.go.ready { background: var(--accent); }
.go:disabled { opacity: 0.7; cursor: default; }
.arrow {
  display: grid; place-items: center; width: 28px; height: 28px;
  border-radius: 50%; background: var(--surface); color: var(--text);
}
.privacy { margin: 16px 0 0; font-size: 11px; line-height: 1.45; color: var(--muted); }
.switch { margin: 14px 0 0; text-align: center; font-size: 13px; color: var(--muted); }
.link {
  padding: 0; border: 0; background: none; color: var(--accent); font: inherit;
  text-decoration: underline; cursor: pointer;
}
</style>
