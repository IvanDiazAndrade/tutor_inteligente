// Claves para reintentar sin repetir el efecto (cabecera Idempotency-Key). Si una petición se
// corta, no se sabe si el servidor la procesó: al repetir la misma acción se envía la misma
// clave y el servidor devuelve lo que ya respondió, sin contar otro error ni descontar otra
// pista. La "firma" identifica la acción: operación, ejercicio y respuesta escrita.
const claves = new Map<string, string>();

const nueva = () =>
  `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12).padEnd(10, '0')}`;

export function claveDe(firma: string): string {
  const clave = claves.get(firma) ?? nueva();
  claves.set(firma, clave);
  return clave;
}

// Al recibir una respuesta: la próxima vez que se repita la acción, será una acción nueva.
export function soltarClave(firma: string): void {
  claves.delete(firma);
}
