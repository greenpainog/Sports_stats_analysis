<!-- The page frame: logo, search and Sign in on top, the menu on the left, the page on the right.
     On narrow screens the menu becomes a slide-in panel behind the ☰ button. -->
<script setup>
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AccountMenu from './components/AccountMenu.vue'
import AccountPopup from './components/AccountPopup.vue'
import AppIcon from './components/AppIcon.vue'
import AppLogo from './components/AppLogo.vue'
import AppSidebar from './components/AppSidebar.vue'
import SearchBar from './components/SearchBar.vue'
import { loadSession } from './lib/session.js'

const menuOpen = ref(false)
loadSession()
const route = useRoute()
watch(() => route.fullPath, () => { menuOpen.value = false })
</script>

<template>
  <div class="shell">
    <header class="top">
      <button class="menu-button" :aria-expanded="menuOpen" aria-label="Menu" @click="menuOpen = !menuOpen">
        <AppIcon :name="menuOpen ? 'close' : 'menu'" />
      </button>
      <AppLogo class="logo" />
      <SearchBar v-if="route.name !== 'home'" class="top-search" />
      <AccountMenu class="account" />
    </header>
    <aside class="side" :class="{ open: menuOpen }">
      <AppSidebar @navigate="menuOpen = false" />
    </aside>
    <div v-if="menuOpen" class="backdrop" @click="menuOpen = false" />
    <main class="page">
      <RouterView />
    </main>
    <AccountPopup />
  </div>
</template>

<style scoped>
.shell {
  display: grid;
  grid-template-columns: 230px minmax(0, 1fr) auto;
  grid-template-rows: auto 1fr;
  grid-template-areas: 'logo top account' 'side page page';
  column-gap: 24px;
  max-width: 1280px;
  margin: 0 auto;
  padding: 14px 24px 40px;
  min-height: 100vh;
}
.top { display: contents; }
.logo { grid-area: logo; align-self: center; }
.top-search { grid-area: top; }
.account { grid-area: account; align-self: center; justify-self: end; }
.side { grid-area: side; padding-top: 18px; }
.page { grid-area: page; padding-top: 18px; min-width: 0; }
.menu-button, .backdrop { display: none; }

@media (max-width: 860px) {
  .shell {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto auto 1fr;
    grid-template-areas: 'bar' 'search' 'page';
    padding: 10px 14px 32px;
  }
  .top { display: contents; }
  .menu-button {
    grid-area: bar;
    display: flex;
    justify-self: start;
    background: none;
    border: 0;
    padding: 8px;
    cursor: pointer;
    color: var(--text);
  }
  .logo { grid-area: bar; justify-self: center; }
  .account { grid-area: bar; justify-self: end; }
  .top-search { grid-area: search; margin-top: 10px; }
  .side {
    position: fixed;
    inset: 0 auto 0 0;
    width: 260px;
    padding: 64px 14px 20px;
    background: var(--bg);
    transform: translateX(-100%);
    transition: transform 0.2s;
    z-index: 20;
    overflow-y: auto;
  }
  .side.open { transform: none; }
  .menu-button { position: relative; z-index: 30; }
  .backdrop { display: block; position: fixed; inset: 0; background: rgb(0 0 0 / 0.4); z-index: 10; }
}
</style>
