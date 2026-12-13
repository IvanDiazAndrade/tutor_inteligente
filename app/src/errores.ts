// Un solo lugar para dejar constancia de los errores que el usuario no ve o ve en simple. Van a la
// consola: Metro en desarrollo, `adb logcat` en un APK. Nunca se le pasa un token, un PIN, una
// contraseña ni lo que escribió el niño.
export function registrarError(contexto: string, error: unknown): void {
  console.error(`[${contexto}]`, error);
}
