import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import './styles.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'home', component: () => import('./views/HomeView.vue') },
    { path: '/search', name: 'search', component: () => import('./views/SearchView.vue') },
    { path: '/league/:id', name: 'league', component: () => import('./views/LeagueView.vue'), props: true },
    { path: '/scores', name: 'scores', component: () => import('./views/ScoresView.vue') },
    { path: '/game/:id', name: 'game', component: () => import('./views/BoxScoreView.vue'), props: true },
    { path: '/player/:id', name: 'player', component: () => import('./views/PlayerView.vue'), props: true },
    { path: '/preview/:league/:id', name: 'preview', component: () => import('./views/PreviewView.vue'), props: true },
    { path: '/injuries/import', name: 'injury-import', component: () => import('./views/InjuryImportView.vue') },
    { path: '/odds/import', name: 'odds-import', component: () => import('./views/OddsImportView.vue') },
    { path: '/team/:id', name: 'team', component: () => import('./views/TeamView.vue'), props: true },
    { path: '/examples', name: 'examples', component: () => import('./views/ExamplesView.vue') },
    { path: '/:rest(.*)*', name: 'not-found', component: () => import('./views/NotFoundView.vue') },
  ],
  // A new page starts at the top; an address ending in #<element id> (e.g. #step-up-away) goes to that element.
  // (The import pages' JSON after # is no id, so they start at the top too.)
  scrollBehavior: (to) => (/^#[\w-]+$/.test(to.hash) ? { el: to.hash, top: 16 } : { top: 0 }),
})

router.afterEach((to) => {
  document.title = to.name === 'search' && to.query.q ? `${to.query.q} · GreenStats` : 'GreenStats'
})

createApp(App).use(router).mount('#app')
