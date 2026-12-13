import { type Href, router } from 'expo-router';

import { api } from '@/api/cliente';
import type { PerfilRecordado, Rol } from '@/sesion/SesionContext';

type Sesion = {
  iniciar: (token: string, rol: Rol) => Promise<void>;
  recordarPerfiles: (lista: PerfilRecordado[]) => Promise<void>;
  recordarCorreo: (correo: string) => Promise<void>;
};

// Después de ingresar se recuerdan en este dispositivo el correo del apoderado (para que al
// volver al panel solo escriba su contraseña) y los perfiles de los estudiantes de la cuenta
// (hasta 3), para que cada niño elija el suyo en el acceso y entre con su PIN. Luego se va a la
// pantalla de acceso, desde donde el apoderado abre el panel sin volver a escribir nada durante 15
// minutos (MINUTOS_PANEL_SIN_CONTRASENA) o hasta que toque "Salir". Si volvía a entrar al panel (el teléfono ya recordaba su correo), va directo
// a él; si venía de "+ Agregar estudiante" en el acceso, al formulario del perfil nuevo. Si la cuenta todavía no tiene estudiantes, se pide crear el primero (CU-9).
export async function entrarComoApoderado(
  token: string,
  correo: string,
  sesion: Sesion,
  destino: Href = '/',
) {
  await sesion.iniciar(token, 'apoderado');
  await sesion.recordarCorreo(correo);
  const estudiantes = await api.estudiantesDelApoderado(token);
  await sesion.recordarPerfiles(estudiantes.map(({ id, alias, curso }) => ({ id, alias, curso })));
  router.replace(estudiantes.length > 0 ? destino : '/apoderado/perfil');
}
