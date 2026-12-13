import * as SecureStore from 'expo-secure-store';

import { registrarError } from '@/errores';

// Lecciones que cada estudiante ya vio en este teléfono (RF-D9): la primera vez que abre una
// unidad, Octavio da la lección; después se va directo a los ejercicios, desde donde puede
// volver a verla. Se guarda por estudiante, porque hasta 3 hermanos comparten el teléfono.
// Si falla el almacenamiento, se trata como no vista: a lo más, la lección se repite.
const clave = (estudianteId: string) => `lecciones-vistas.${estudianteId}`;

async function leer(estudianteId: string): Promise<string[]> {
  try {
    const guardado = await SecureStore.getItemAsync(clave(estudianteId));
    const lista: unknown = guardado ? JSON.parse(guardado) : [];
    return Array.isArray(lista) ? lista.filter((x): x is string => typeof x === 'string') : [];
  } catch (e) {
    registrarError('leer las lecciones vistas', e);
    return [];
  }
}

export async function leccionVista(estudianteId: string, unidadId: string) {
  return (await leer(estudianteId)).includes(unidadId);
}

export async function marcarLeccionVista(estudianteId: string, unidadId: string) {
  const vistas = await leer(estudianteId);
  if (vistas.includes(unidadId)) return;
  try {
    await SecureStore.setItemAsync(clave(estudianteId), JSON.stringify([...vistas, unidadId]));
  } catch (e) {
    registrarError('guardar la lección vista', e);
  }
}

export async function olvidarLeccionesVistas(estudianteId: string) {
  try {
    await SecureStore.deleteItemAsync(clave(estudianteId));
  } catch (e) {
    registrarError('olvidar las lecciones vistas', e);
  }
}
