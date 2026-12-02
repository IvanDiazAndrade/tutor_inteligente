import { router } from 'expo-router';

import { api } from '@/api/cliente';
import type { PerfilRecordado, Rol } from '@/sesion/SesionContext';

// Después de ingresar se recuerdan en este dispositivo los perfiles de los estudiantes de la
// cuenta (hasta 3), para que cada niño elija el suyo en el acceso y entre con su PIN. Si la
// cuenta todavía no tiene estudiantes, se pide crear el primero (CU-9).
export async function entrarComoApoderado(
  token: string,
  iniciar: (token: string, rol: Rol) => Promise<void>,
  recordarPerfiles: (lista: PerfilRecordado[]) => Promise<void>,
) {
  await iniciar(token, 'apoderado');
  const estudiantes = await api.estudiantesDelApoderado(token);
  await recordarPerfiles(estudiantes.map(({ id, alias, curso }) => ({ id, alias, curso })));
  router.replace(estudiantes.length > 0 ? '/apoderado' : '/apoderado/perfil');
}
