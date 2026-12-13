// Cliente HTTP de la API. En el emulador de Android, 10.0.2.2 es el "localhost" del PC.
// Para un teléfono real o para Render, definir EXPO_PUBLIC_API_URL (ver .env.example).
// Los tipos vienen de esquema.ts, generado desde el OpenAPI del backend (npm run api:tipos).
import { claveDe, soltarClave } from '@/api/claves';
import type { components } from '@/api/esquema';
import { registrarError } from '@/errores';

export type Esquemas = components['schemas'];
export type PerfilEstudiante = Esquemas['PerfilEstudiante'];
export type UnidadEstudiante = Esquemas['UnidadEstudiante'];
export type LeccionEstudiante = Esquemas['LeccionEstudiante'];
export type Token = Esquemas['Token'];
export type PanelApoderado = Esquemas['PanelApoderado'];

// Solo en desarrollo se supone el emulador: un APK compilado sin la URL no podría conectarse nunca, y
// así se nota al abrirlo y no cuando lo tiene un evaluador.
export function resolverUrl(url: string | undefined, dev: boolean): string {
  if (url) return url;
  if (dev) return 'http://10.0.2.2:8000';
  throw new Error('Falta EXPO_PUBLIC_API_URL: hay que definirla al compilar la app (eas.json).');
}

export const API_URL = resolverUrl(process.env.EXPO_PUBLIC_API_URL, __DEV__);

// Siempre mayor que lo que puede tardar el servidor (hasta unos 7 s si el LLM está lento): si la
// app se rinde antes, el niño ve un error aunque su respuesta sí se haya registrado. El margen
// cubre también parte del arranque en frío de Render.
const TIEMPO_MAXIMO_MS = 20000;

// Error con el código HTTP y un mensaje listo para mostrar. estado 0 = sin conexión.
export class ErrorApi extends Error {
  constructor(
    public readonly estado: number,
    mensaje: string,
  ) {
    super(mensaje);
  }
}

// El texto que ve el usuario. Un error que no es de la API es un defecto de la app: se registra.
export function mensajeDeError(contexto: string, e: unknown): string {
  if (e instanceof ErrorApi) return e.message;
  registrarError(contexto, e);
  return 'Algo salió mal. Intenta otra vez.';
}

// `firma` identifica una acción que no debe contarse dos veces al reintentar (ver claves.ts).
type Opciones = { cuerpo?: unknown; token?: string | null; firma?: string };

async function pedir<T>(
  metodo: 'GET' | 'POST' | 'PATCH' | 'DELETE',
  ruta: string,
  op: Opciones = {},
): Promise<T> {
  const { firma } = op;
  try {
    const datos = await enviar<T>(metodo, ruta, op);
    if (firma) soltarClave(firma);
    return datos;
  } catch (e) {
    // Sin respuesta o con un error del servidor, la acción pudo quedar hecha: se conserva la
    // clave. Cualquier otro error (4xx) ya es una respuesta definitiva.
    const definitivo = e instanceof ErrorApi && e.estado >= 400 && e.estado < 500;
    if (firma && definitivo) soltarClave(firma);
    throw e;
  }
}

async function enviar<T>(
  metodo: 'GET' | 'POST' | 'PATCH' | 'DELETE',
  ruta: string,
  op: Opciones,
): Promise<T> {
  const controlador = new AbortController();
  const temporizador = setTimeout(() => controlador.abort(), TIEMPO_MAXIMO_MS);
  const sinConexion = (causa: unknown) => {
    registrarError(`${metodo} ${ruta}`, causa);
    return new ErrorApi(0, 'No pudimos conectar con el servidor. Revisa tu conexión.');
  };
  let respuesta: Response;
  let texto: string;
  try {
    respuesta = await fetch(`${API_URL}${ruta}`, {
      method: metodo,
      signal: controlador.signal,
      headers: {
        ...(op.cuerpo !== undefined && { 'Content-Type': 'application/json' }),
        ...(op.token && { Authorization: `Bearer ${op.token}` }),
        ...(op.firma && { 'Idempotency-Key': claveDe(op.firma) }),
      },
      body: op.cuerpo !== undefined ? JSON.stringify(op.cuerpo) : undefined,
    });
    texto = await respuesta.text(); // dentro del plazo: el cuerpo también puede quedarse a medias
  } catch (e) {
    throw sinConexion(e);
  } finally {
    clearTimeout(temporizador);
  }

  if (respuesta.status === 204) return undefined as T; // sin cuerpo (p. ej., al borrar)
  let datos: unknown;
  try {
    datos = JSON.parse(texto);
  } catch (e) {
    // Un 200 que no es JSON no viene de la API: es la página de un wifi que pide iniciar sesión.
    if (respuesta.ok) throw sinConexion(e);
  }
  if (!respuesta.ok) {
    const detalle = (datos as { detail?: unknown } | null | undefined)?.detail;
    // FastAPI entrega un texto en los errores propios y una lista en los de validación.
    let mensaje = 'Algo salió mal. Intenta otra vez.';
    if (typeof detalle === 'string') mensaje = detalle;
    else if (Array.isArray(detalle)) mensaje = 'Revisa los datos ingresados.';
    throw new ErrorApi(respuesta.status, mensaje);
  }
  return datos as T;
}

export type Salud = { estado: string; version: string; base_datos: string };

export const api = {
  salud: () => pedir<Salud>('GET', '/salud'),

  registrarApoderado: (email: string, contrasena: string) =>
    pedir<Esquemas['ApoderadoCreado']>('POST', '/auth/apoderado/registro', {
      cuerpo: { email, contrasena },
    }),
  ingresarApoderado: (email: string, contrasena: string) =>
    pedir<Token>('POST', '/auth/apoderado/login', { cuerpo: { email, contrasena } }),
  ingresarEstudiante: (estudianteId: string, pin: string) =>
    pedir<Token>('POST', '/auth/estudiante/login', { cuerpo: { estudianteId, pin } }),

  // Hasta 3 estudiantes por cuenta (RF-A1), cada uno con su PIN.
  estudiantesDelApoderado: (token: string) =>
    pedir<PerfilEstudiante[]>('GET', '/apoderado/estudiantes', { token }),
  crearEstudiante: (token: string, datos: Esquemas['EstudianteNuevo']) =>
    pedir<PerfilEstudiante>('POST', '/apoderado/estudiantes', { token, cuerpo: datos }),
  editarEstudiante: (token: string, id: string, cambios: Esquemas['EstudianteCambios']) =>
    pedir<PerfilEstudiante>('PATCH', `/apoderado/estudiantes/${id}`, { token, cuerpo: cambios }),
  // Borra el perfil y todo su historial (RF-A6); no se puede deshacer.
  borrarEstudiante: (token: string, id: string) =>
    pedir<void>('DELETE', `/apoderado/estudiantes/${id}`, { token }),
  // Borra la cuenta, sus estudiantes y todo su avance; no se puede deshacer.
  borrarCuenta: (token: string, contrasena: string) =>
    pedir<void>('DELETE', '/apoderado/cuenta', { token, cuerpo: { contrasena } }),
  panelApoderado: (token: string, id: string) =>
    pedir<PanelApoderado>('GET', `/apoderado/estudiantes/${id}/dashboard`, { token }),

  perfilEstudiante: (token: string) =>
    pedir<PerfilEstudiante>('GET', '/estudiante/perfil', { token }),
  progreso: (token: string) =>
    pedir<Esquemas['ProgresoEstudiante']>('GET', '/estudiante/progreso', { token }),
  unidades: (token: string) => pedir<UnidadEstudiante[]>('GET', '/estudiante/unidades', { token }),
  lecciones: (token: string) =>
    pedir<LeccionEstudiante[]>('GET', '/estudiante/lecciones', { token }),

  // Ejercicio (F1, F2, F3 y RF-P7). La app nunca recibe la respuesta ni la solución.
  servirEjercicio: (token: string, unidadId: string) =>
    pedir<EjercicioServido>('POST', `/estudiante/unidades/${unidadId}/ejercicio`, { token }),
  responder: (token: string, servidoId: string, respuesta: string, tiempoSegundos: number) =>
    pedir<RespuestaTutor>('POST', `/estudiante/servidos/${servidoId}/respuestas`, {
      token,
      cuerpo: { respuesta, tiempoSegundos },
      firma: `respuestas:${servidoId}:${respuesta}`,
    }),
  pedirPista: (token: string, servidoId: string) =>
    pedir<Esquemas['PistaTutor']>('POST', `/estudiante/servidos/${servidoId}/pistas`, {
      token,
      firma: `pistas:${servidoId}`,
    }),
  noEntiendo: (token: string, servidoId: string) =>
    pedir<Esquemas['Mensaje']>('POST', `/estudiante/servidos/${servidoId}/no-entiendo`, {
      token,
    }),
  resolverJuntos: (token: string, servidoId: string) =>
    pedir<Esquemas['ExplicacionGuiada']>(
      'POST',
      `/estudiante/servidos/${servidoId}/resolver-juntos`,
      { token, firma: `resolver-juntos:${servidoId}` },
    ),
};

export type EjercicioServido = Esquemas['EjercicioParaEstudiante'];
export type RespuestaTutor = Esquemas['RespuestaTutor'];

// Compatibilidad con la pantalla de diagnóstico (tarea 36).
export const obtenerSalud = api.salud;
