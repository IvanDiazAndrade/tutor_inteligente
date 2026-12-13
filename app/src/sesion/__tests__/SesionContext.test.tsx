import { act, renderHook } from '@testing-library/react-native';
import * as SecureStore from 'expo-secure-store';

import { panelSinContrasena, ProveedorSesion, useSesion } from '@/sesion/SesionContext';

const { datos } = SecureStore as unknown as { datos: Map<string, string> };
const borrar = SecureStore.deleteItemAsync as jest.Mock;
const guardar = SecureStore.setItemAsync as jest.Mock;

const montar = async () => {
  const { result, unmount } = await renderHook(() => useSesion(), { wrapper: ProveedorSesion });
  await act(async () => {});
  return { sesion: result, unmount };
};

const ingresar = async () => {
  const montada = await montar();
  await act(() => montada.sesion.current.iniciar('token', 'apoderado'));
  await act(() => montada.sesion.current.recordarCorreo('p@ejemplo.cl'));
  await act(() => montada.sesion.current.recordarPerfil({ id: '1', alias: 'Vale', curso: 5 }));
  return montada;
};

beforeEach(() => {
  datos.clear();
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  borrar.mockImplementation(async (clave: string) => void datos.delete(clave));
  guardar.mockImplementation(async (clave: string, v: string) => void datos.set(clave, v));
  jest.mocked(console.error).mockRestore();
});

it('cerrar borra la sesión del teléfono', async () => {
  const { sesion, unmount } = await ingresar();
  await act(() => sesion.current.cerrar());
  expect(sesion.current.sesion).toBeNull();
  await unmount();
  expect((await montar()).sesion.current.sesion).toBeNull();
});

it('si el teléfono no puede borrar, cierra igual y al volver a abrir sigue cerrada', async () => {
  const { sesion, unmount } = await ingresar();
  borrar.mockRejectedValue(new Error('Keystore'));
  await act(() => sesion.current.cerrar());
  expect(sesion.current.sesion).toBeNull();
  expect(console.error).toHaveBeenCalled();
  await unmount();
  expect((await montar()).sesion.current.sesion).toBeNull();
});

it('si el almacenamiento no responde en absoluto, cierra igual', async () => {
  const { sesion } = await ingresar();
  borrar.mockRejectedValue(new Error('Keystore'));
  guardar.mockRejectedValue(new Error('Keystore'));
  await act(() => sesion.current.cerrar());
  expect(sesion.current.sesion).toBeNull();
});

it('olvidar el dispositivo limpia todo aunque falle uno de los borrados', async () => {
  const { sesion } = await ingresar();
  borrar.mockRejectedValueOnce(new Error('Keystore'));
  await act(() => sesion.current.olvidarDispositivo());
  const { sesion: s, perfiles, correo } = sesion.current;
  expect([s, perfiles, correo]).toEqual([null, [], null]);
  expect(datos.has('tutor.perfiles') || datos.has('tutor.correo')).toBe(false);
});

it('un dato guardado ilegible se ignora', async () => {
  datos.set('tutor.sesion', '{roto');
  expect((await montar()).sesion.current.sesion).toBeNull();
  expect(console.error).toHaveBeenCalled();
});

describe('panelSinContrasena', () => {
  const desde = 1_000_000;
  const tras = (minutos: number) => desde + minutos * 60_000;
  const apoderado = { token: 't', rol: 'apoderado' as const, desde };

  it('vale 15 minutos', () => {
    expect(panelSinContrasena(apoderado, tras(14))).toBe(true);
    expect(panelSinContrasena(apoderado, tras(16))).toBe(false);
  });

  it('nunca sin sesión de apoderado', () => {
    expect(panelSinContrasena(null, desde)).toBe(false);
    expect(panelSinContrasena({ ...apoderado, rol: 'estudiante' }, desde)).toBe(false);
    expect(panelSinContrasena({ token: 't', rol: 'apoderado' }, desde)).toBe(false);
  });
});
