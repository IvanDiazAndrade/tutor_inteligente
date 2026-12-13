import * as Speech from 'expo-speech';

// Las voces en español del teléfono, con el idioma escrito siempre igual (es-CL). null: el motor
// de voz todavía no informa ninguna, en ningún idioma (en Android tarda en arrancar).
export async function vocesEnEspanol() {
  const todas = await Speech.getAvailableVoicesAsync();
  if (todas.length === 0) return null;
  return todas
    .map((v) => ({ id: v.identifier, idioma: v.language.replace('_', '-') }))
    .filter((v) => /^(es|spa)\b/i.test(v.idioma));
}
