<!-- Placeholder: the scores page with its calendar is phase B. -->
<template>
  <div class="scores">
    <header class="banner"><h1>Scores</h1></header>
    <section class="card soon">
      <p class="muted">Results and upcoming games by date, with a calendar, are coming in the next step.</p>
    </section>
  </div>
</template>

<style scoped>
.scores { display: flex; flex-direction: column; gap: 18px; }
.banner {
  padding: 26px 24px;
  border-radius: 18px;
  background: linear-gradient(135deg, var(--brand), var(--brand-2));
  color: var(--on-brand);
}
.soon { padding: 18px; }
.soon p { margin: 0; }
</style>
