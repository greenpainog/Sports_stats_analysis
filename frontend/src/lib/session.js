// What this browser may do, from GET /session (api/main.py): on the public site (Azure) anyone can read,
// while search (it costs money per question) and the imports need the owner's key or the admin account.
// On a PC without a key everything is allowed, and the odds (kept on that PC only) show only there.
// `accounts`: signing up and in with an email is on; `account`: { email, role } when signed in to one.
import { computed, reactive } from 'vue'
import { accountRequest, getSession, signIn, signOut } from './api.js'
import { LEAGUES } from './stats.js'

export const session = reactive({ loaded: false, public: false, signedIn: false, accounts: false, account: null, nba: false })

function apply(data) {
  session.public = Boolean(data?.public)
  session.signedIn = Boolean(data?.signed_in)
  session.accounts = Boolean(data?.accounts)
  session.account = data?.account ?? null
  session.nba = Boolean(data?.nba)
  session.loaded = true
}

export async function loadSession() {
  try {
    apply(await getSession())
  } catch {
    apply(null)
  }
}

/** Sign in with the key: returns an error message, or null when it worked. */
export async function signInWith(key) {
  const { session: data, error } = await signIn(key)
  if (error) return error
  apply(data)
  return null
}

/** Sign up or in to an account ('sign-up' or 'sign-in'): returns an error message, or null when it worked. */
export async function accountWith(action, email, password) {
  const { session: data, error } = await accountRequest(action, email, password)
  if (error) return error
  apply(data)
  return null
}

export async function signOutNow() {
  apply(await signOut())
}

/** Owner-only actions (anything that writes): on a PC, or signed in on the public site. */
export const canImport = computed(() => session.loaded && (!session.public || session.signedIn))
/** The leagues whose games are here: the NBA is on the owner's PC only for now. */
export const shownLeagues = computed(() => LEAGUES.filter((l) => l.id !== 'nba' || session.nba))
/** Odds live on the owner's PC only, never on the public site. */
export const oddsHere = computed(() => session.loaded && !session.public)
