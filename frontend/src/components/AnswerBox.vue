<!-- The colored box at the top of an answer: the sentence, then any notes. -->
<script setup>
defineProps({
  text: { type: String, required: true },
  notes: { type: Array, default: () => [] },
  source: { type: String, default: '' },   // e.g. "Answered by the agent"
  html: { type: Boolean, default: false },  // text is already-escaped HTML (agent answers)
})
</script>

<template>
  <section class="answer">
    <!-- v-html only for agent text, which lib/text.js escapes first -->
    <div v-if="html" class="text" v-html="text" />
    <p v-else class="text">{{ text }}</p>
    <ul v-if="notes.length" class="notes">
      <li v-for="note in notes" :key="note">{{ note }}</li>
    </ul>
    <p v-if="source" class="source">{{ source }}</p>
  </section>
</template>

<style scoped>
.answer {
  padding: 24px 28px;
  border-radius: 18px;
  background: linear-gradient(135deg, var(--brand), var(--brand-2));
  color: var(--on-brand);
}
.text { margin: 0; font-size: clamp(17px, 2.2vw, 21px); line-height: 1.5; white-space: pre-line; }
.notes { margin: 14px 0 0; padding-left: 18px; font-size: 14px; opacity: 0.85; }
/* Tables the agent wrote (lib/text.js): smaller than the sentence, scrolling sideways if wide. */
.text :deep(.md-table) { overflow-x: auto; margin: 4px 0; white-space: normal; }
.text :deep(table) { border-collapse: collapse; font-size: 14px; line-height: 1.35; }
.text :deep(th), .text :deep(td) { padding: 5px 12px 5px 0; text-align: left; border-bottom: 1px solid rgba(255, 255, 255, 0.18); }
.text :deep(th) { font-weight: 700; opacity: 0.85; }
.source { margin: 12px 0 0; font-size: 12px; opacity: 0.7; text-transform: uppercase; letter-spacing: 0.04em; }
</style>
