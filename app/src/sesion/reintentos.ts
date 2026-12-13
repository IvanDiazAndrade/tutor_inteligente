import { api, type Esquemas, ErrorApi, type PerfilEstudiante } from '@/api/cliente';
import { registrarError } from '@/errores';

// Sin respuesta, o con un error del servidor, no se sabe si la acción quedó hecha.
const pudoQuedarHecho = (e: unknown) =>
  e instanceof ErrorApi && (e.estado === 0 || e.estado >= 500);

// Crea el perfil de un estudiante sin duplicarlo. Si no se sabe si un intento quedó hecho, se busca
// entre los de la cuenta uno con ese apodo y curso que no estuviera antes (`conocidos`).
// `incierto` dura lo que el formulario: recuerda que el intento anterior quedó en duda.
export async function crearSinDuplicar(
  token: string,
  datos: Esquemas['EstudianteNuevo'],
  conocidos: PerfilEstudiante[],
  incierto: { current: boolean },
): Promise<PerfilEstudiante> {
  const buscar = async () => {
    const lista = await api.estudiantesDelApoderado(token);
    incierto.current = false;
    return lista.find(
      (p) =>
        p.alias === datos.alias &&
        p.curso === datos.curso &&
        !conocidos.some((antes) => antes.id === p.id),
    );
  };

  if (incierto.current) {
    const creado = await buscar();
    if (creado) return creado;
  }
  try {
    return await api.crearEstudiante(token, datos);
  } catch (e) {
    if (!pudoQuedarHecho(e)) throw e;
    incierto.current = true;
    const creado = await buscar().catch((alBuscar) => {
      registrarError('buscar el perfil creado', alBuscar);
    });
    if (creado) return creado;
    throw e;
  }
}

// Crea la cuenta e ingresa. Si el correo ya tiene cuenta o no se sabe si se creó, puede ser de un
// intento anterior de la misma persona: se prueba ingresar con los mismos datos. Si no resulta, se
// muestra el error original.
export async function registrarEIngresar(correo: string, contrasena: string): Promise<string> {
  let original: unknown = null;
  try {
    await api.registrarApoderado(correo, contrasena);
  } catch (e) {
    const yaExiste = e instanceof ErrorApi && e.estado === 409;
    if (!yaExiste && !pudoQuedarHecho(e)) throw e;
    original = e;
  }
  try {
    return (await api.ingresarApoderado(correo, contrasena)).token;
  } catch (e) {
    throw original ?? e;
  }
}
