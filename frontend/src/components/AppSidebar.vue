<!-- Left menu: Home (opens to the leagues), Scores, Examples, and the dark mode switch. -->
<script setup>
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import SignInForm from './SignInForm.vue'
import ThemeToggle from './ThemeToggle.vue'
import { session, shownLeagues, signOutNow } from '../lib/session.js'

defineEmits(['navigate'])

const open = ref(true)
const signingIn = ref(false)
const SOON = computed(() => [
  ...(session.nba ? [] : [{ name: 'NBA', icon: 'basketball' }]),
  { name: 'NFL', icon: 'football' },
  { name: 'Soccer', icon: 'soccer' },
])
</script>

<template>
  <nav class="sidebar" aria-label="Main">
    <div class="group card">
      <div class="home-row">
        <RouterLink to="/" class="item" exact-active-class="active" @click="$emit('navigate')">
          <AppIcon name="home" /> Home
        </RouterLink>
        <button class="expand" :aria-expanded="open" aria-controls="league-list"
                :aria-label="open ? 'Hide leagues' : 'Show leagues'" @click="open = !open">
          <AppIcon name="chevron" :size="18" :class="{ flipped: open }" />
        </button>
      </div>
      <ul v-show="open" id="league-list" class="sub">
        <li v-for="league in shownLeagues" :key="league.id">
          <RouterLink :to="`/league/${league.id}`" class="item" active-class="active" @click="$emit('navigate')">
            <AppIcon name="basketball" /> {{ league.name }}
          </RouterLink>
        </li>
        <li v-for="sport in SOON" :key="sport.name">
          <span class="item disabled" aria-disabled="true">
            <AppIcon :name="sport.icon" /> {{ sport.name }} <span class="tag">Soon</span>
          </span>
        </li>
      </ul>
      <RouterLink to="/scores" class="item" active-class="active" @click="$emit('navigate')">
        <AppIcon name="scores" /> Scores
      </RouterLink>
    </div>

    <div class="group card">
      <RouterLink to="/examples" class="item" active-class="active" @click="$emit('navigate')">
        <AppIcon name="examples" /> Examples
      </RouterLink>
    </div>

    <div v-if="session.public" class="group card owner">
      <template v-if="session.signedIn">
        <span class="muted small">Signed in: search is on.</span>
        <button type="button" class="link" @click="signOutNow">Sign out</button>
      </template>
      <template v-else>
        <button type="button" class="link" :aria-expanded="signingIn" @click="signingIn = !signingIn">Owner sign-in</button>
        <SignInForm v-if="signingIn" @signed-in="signingIn = false" />
      </template>
    </div>

    <ThemeToggle class="theme" />
  </nav>
</template>

<style scoped>
.sidebar {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.group { padding: 8px; }
.home-row { display: flex; align-items: center; }
.home-row .item { flex: 1; }
.expand {
  background: none;
  border: 0;
  cursor: pointer;
  padding: 6px;
  border-radius: 8px;
  color: var(--muted);
  display: flex;
}
.expand:hover { background: var(--surface-2); }
.expand svg { transition: transform 0.15s; }
.expand .flipped { transform: rotate(180deg); }
.sub { list-style: none; margin: 0; padding: 0 0 0 14px; }
.item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 7px 10px;
  border-radius: 8px;
  color: var(--text);
  font-weight: 500;
  text-decoration: none;
}
a.item:hover { background: var(--surface-2); text-decoration: none; }
.item.active { color: var(--accent); }
.item.disabled { color: var(--disabled); cursor: not-allowed; }
.tag {
  font-size: 10px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  padding: 1px 6px;
  border-radius: 6px;
  background: var(--surface-2);
  color: var(--muted);
}
.theme { margin-top: 4px; }
.owner { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; padding: 10px 12px; }
.owner :deep(input) { width: 100%; }
.link { border: none; background: none; padding: 0; color: var(--accent); cursor: pointer; font: inherit; font-size: 14px; }
.link:hover { text-decoration: underline; }
.small { font-size: 13px; }
</style>
