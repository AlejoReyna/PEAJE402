/* ============================================================================
   Peaje 402 · Textos, etiquetas y estados centralizados (español mexicano)
   Modifica este archivo para ajustar mensajes, botones o textos del recorrido.
   ============================================================================ */

window.PEAJE_COPY = {
  brand: "Peaje 402",
  tagline: "Un plugin de WordPress: cuando un agente de IA compatible pide un artículo, el sitio responde HTTP 402 con el precio en pesos y el dueño del agente aprueba un cobro CoDi una sola vez.",
  whoPays: "Quién cobra: el editor de Crónica Regia recibe en su CLABE vía CoDi (pey). Quién controla el gasto: el dueño del agente fija el presupuesto y el tope por fuente.",
  primaryAction: "Dale $10 a un agente",
  secondaryAction: "Leer artículo como persona (gratis)",
  approveWebhook: "Aprobar CoDi simulado",
  approvePoll: "Recuperar recarga sin webhook",
  rejectPush: "Rechazar CoDi",
  retryAction: "Volver a intentar",
  resetAction: "Volver a empezar",
  downloadReceipt: "Descargar recibo (JSON)",
  copyReceipt: "Copiar resumen",
  evidenceToggle: "Ver evidencia técnica",
  otherBudgetTitle: "Prueba otro presupuesto",
  preset10Label: "Estándar ($10 · tope $5)",
  preset5Label: "Presupuesto corto ($5 · tope diario $5)",
  applyBudgetAction: "Aplicar presupuesto y reiniciar",
  phases: {
    ready: "Listo para empezar",
    awaiting_approval: "Esperando que el dueño apruebe el cobro CoDi",
    completed: "Recorrido completado",
    rejected: "Push rechazado · puedes volver a intentar",
    error: "Error en un servicio · puedes reanudar",
  },
  tabs: {
    agent: "Agente",
    reader: "Lector",
    editor: "Editor",
  },
  accountingNote: "La recarga CoDi es el ingreso bancario del editor. Los consumos utilizan ese saldo; nunca se suman recargas y consumos como ingresos distintos.",
};
