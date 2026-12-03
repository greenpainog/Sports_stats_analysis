<!-- Temporary logo: a green badge with a white tick, then the name. -->
<template>
  <RouterLink to="/" class="logo" aria-label="GreenStats home">
    <svg viewBox="0 0 32 32" width="30" height="30" aria-hidden="true">
      <path class="badge" d="M16 1.5l3.6 2.6 4.4-.3 1.6 4.1 3.8 2.2-.7 4.4 1.9 4-3 3.3-.2 4.4-4.2 1.4-2.4 3.7-4.3-1-4.3 1-2.4-3.7-4.2-1.4-.2-4.4-3-3.3 1.9-4-.7-4.4 3.8-2.2 1.6-4.1 4.4.3z" />
      <path d="M10 16.5l4 4 8-9" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
    </svg>
    <span>Green<b>Stats</b></span>
  </RouterLink>
</template>

<style scoped>
.logo {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--text);
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.02em;
  text-decoration: none;
}
.logo b { color: var(--accent); font-weight: 800; }
.badge { fill: var(--accent); }
</style>
