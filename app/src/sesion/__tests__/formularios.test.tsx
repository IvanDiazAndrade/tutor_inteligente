import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { router, useLocalSearchParams } from 'expo-router';
import * as SecureStore from 'expo-secure-store';
import type { ReactElement } from 'react';
import { Alert } from 'react-native';

import { api, ErrorApi } from '@/api/cliente';
import PantallaCuenta from '@/app/apoderado/cuenta';
import PantallaPerfil from '@/app/apoderado/perfil';
import RegistroApoderado from '@/app/apoderado/registro';
import { ProveedorSesion } from '@/sesion/SesionContext';

jest.mock('expo-router', () => {
  const { Text } = jest.requireActual('react-native');
  return {
    router: { replace: jest.fn(), push: jest.fn(), back: jest.fn() },
    useLocalSearchParams: jest.fn(),
    Redirect: ({ href }: { href: string }) => <Text>{`redirige a ${href}`}</Text>,
  };
});
jest.mock('react-native-keyboard-controller', () => ({
  KeyboardAvoidingView: jest.requireActual('react-native').View,
}));

const { datos } = SecureStore as unknown as { datos: Map<string, string> };
const SIN_RED = new ErrorApi(0, 'No pudimos conectar con el servidor. Revisa tu conexión.');
const VALE = { id: '1', alias: 'Vale', curso: 5, puntajeTotal: 0 };
const TEO = { id: '2', alias: 'Teo', curso: 4, puntajeTotal: 0 };

const llamada = <K extends keyof typeof api>(nombre: K) =>
  jest.spyOn(api, nombre) as unknown as jest.Mock;

const abrir = async (pantalla: ReactElement, params = {}) => {
  jest.mocked(useLocalSearchParams).mockReturnValue(params);
  const consultas = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
  await render(
    <QueryClientProvider client={consultas}>
      <ProveedorSesion>{pantalla}</ProveedorSesion>
    </QueryClientProvider>,
  );
  await act(async () => {});
};

const llenarPerfil = async (alias = 'Teo') => {
  await fireEvent.changeText(
    await screen.findByPlaceholderText('Apodo (por ejemplo, Vale)'),
    alias,
  );
  await fireEvent.press(screen.getByText('4° básico'));
  await fireEvent.changeText(screen.getByPlaceholderText('PIN de 4 números'), '1357');
  await fireEvent.changeText(screen.getByPlaceholderText('Repite el PIN'), '1357');
};

beforeEach(() => {
  datos.clear();
  datos.set('tutor.sesion', JSON.stringify({ token: 't', rol: 'apoderado' }));
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  jest.restoreAllMocks();
  jest.mocked(router.replace).mockClear();
});

describe('crear un perfil', () => {
  it('si se corta la respuesta pero el perfil quedó creado, sigue sin crear otro', async () => {
    const lista = llamada('estudiantesDelApoderado').mockResolvedValueOnce([VALE]);
    const crear = llamada('crearEstudiante').mockRejectedValue(SIN_RED);
    await abrir(<PantallaPerfil />);
    await llenarPerfil();
    lista.mockResolvedValue([VALE, TEO]);
    await fireEvent.press(screen.getByText('Crear perfil'));

    await waitFor(() =>
      expect(router.replace).toHaveBeenCalledWith({
        pathname: '/apoderado',
        params: { estudiante: '2' },
      }),
    );
    expect(crear).toHaveBeenCalledTimes(1);
    expect(datos.get('tutor.perfiles')).toContain('Teo');
  });

  it('si tampoco se puede consultar, muestra el error y al reintentar revisa antes de crear', async () => {
    const lista = llamada('estudiantesDelApoderado').mockResolvedValueOnce([VALE]);
    const crear = llamada('crearEstudiante').mockRejectedValue(SIN_RED);
    await abrir(<PantallaPerfil />);
    await llenarPerfil();
    lista.mockRejectedValueOnce(SIN_RED);
    await fireEvent.press(screen.getByText('Crear perfil'));
    expect(await screen.findByText(SIN_RED.message)).toBeTruthy();

    lista.mockResolvedValue([VALE, TEO]);
    await fireEvent.press(screen.getByText('Crear perfil'));
    await waitFor(() => expect(router.replace).toHaveBeenCalled());
    expect(crear).toHaveBeenCalledTimes(1);
  });

  it('un hermano que ya existía con el mismo apodo y curso no se confunde con el nuevo', async () => {
    llamada('estudiantesDelApoderado').mockResolvedValue([TEO]);
    llamada('crearEstudiante').mockRejectedValue(SIN_RED);
    await abrir(<PantallaPerfil />);
    await llenarPerfil();
    await fireEvent.press(screen.getByText('Crear perfil'));
    expect(await screen.findByText(SIN_RED.message)).toBeTruthy();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it('un rechazo del servidor se muestra tal cual, sin buscar nada', async () => {
    const lista = llamada('estudiantesDelApoderado').mockResolvedValue([VALE]);
    llamada('crearEstudiante').mockRejectedValue(new ErrorApi(409, 'Máximo 3 estudiantes.'));
    await abrir(<PantallaPerfil />);
    await llenarPerfil();
    await fireEvent.press(screen.getByText('Crear perfil'));
    expect(await screen.findByText('Máximo 3 estudiantes.')).toBeTruthy();
    expect(lista).toHaveBeenCalledTimes(1);
  });

  it('si el teléfono no puede recordarlo, igual continúa: el perfil ya existe', async () => {
    llamada('estudiantesDelApoderado').mockResolvedValue([VALE]);
    llamada('crearEstudiante').mockResolvedValue(TEO);
    await abrir(<PantallaPerfil />);
    await llenarPerfil();
    jest.mocked(SecureStore.setItemAsync).mockRejectedValueOnce(new Error('Keystore'));
    await fireEvent.press(screen.getByText('Crear perfil'));
    await waitFor(() => expect(router.replace).toHaveBeenCalled());
    expect(console.error).toHaveBeenCalled();
  });
});

describe('sesión vencida', () => {
  const VENCIDA = new ErrorApi(401, 'Hay que iniciar sesión.');

  it('al guardar lleva al ingreso', async () => {
    llamada('estudiantesDelApoderado').mockResolvedValue([VALE]);
    llamada('crearEstudiante').mockRejectedValue(VENCIDA);
    await abrir(<PantallaPerfil />);
    await llenarPerfil();
    await fireEvent.press(screen.getByText('Crear perfil'));
    expect(await screen.findByText('redirige a /apoderado/ingreso')).toBeTruthy();
    expect(datos.has('tutor.sesion')).toBe(false);
  });

  const confirmar = () =>
    jest.spyOn(Alert, 'alert').mockImplementation((_t, _m, botones) => {
      botones!.find((b) => b.style === 'destructive')!.onPress!();
    });

  it('al borrar un perfil lleva al ingreso', async () => {
    llamada('estudiantesDelApoderado').mockResolvedValue([VALE]);
    llamada('borrarEstudiante').mockRejectedValue(VENCIDA);
    confirmar();
    await abrir(<PantallaPerfil />, { id: '1' });
    await fireEvent.press(await screen.findByText('Borrar perfil de Vale'));
    expect(await screen.findByText('redirige a /apoderado/ingreso')).toBeTruthy();
  });

  it('al borrar la cuenta lleva al ingreso, y una contraseña equivocada no', async () => {
    const borrar = llamada('borrarCuenta').mockRejectedValueOnce(
      new ErrorApi(403, 'Contraseña incorrecta.'),
    );
    confirmar();
    await abrir(<PantallaCuenta />);
    await fireEvent.changeText(screen.getByPlaceholderText('Tu contraseña'), 'x');
    await fireEvent.press(screen.getAllByText('Borrar mi cuenta').at(-1)!);
    expect(await screen.findByText('Contraseña incorrecta.')).toBeTruthy();

    borrar.mockRejectedValueOnce(VENCIDA);
    await fireEvent.press(screen.getAllByText('Borrar mi cuenta').at(-1)!);
    expect(await screen.findByText('redirige a /apoderado/ingreso')).toBeTruthy();
  });
});

describe('editar un perfil', () => {
  it('que ya no existe lo dice, en vez de ofrecer uno nuevo', async () => {
    llamada('estudiantesDelApoderado').mockResolvedValue([VALE]);
    await abrir(<PantallaPerfil />, { id: 'borrado' });
    expect(await screen.findByText('Ese perfil ya no existe.')).toBeTruthy();
    expect(screen.queryByText('Nuevo estudiante')).toBeNull();
    await fireEvent.press(screen.getByText('Volver'));
    expect(router.replace).toHaveBeenCalledWith('/apoderado');
  });

  it('que existe abre sus datos', async () => {
    llamada('estudiantesDelApoderado').mockResolvedValue([VALE]);
    await abrir(<PantallaPerfil />, { id: '1' });
    expect(await screen.findByText('Editar perfil de Vale')).toBeTruthy();
  });
});

describe('crear la cuenta', () => {
  const crearCuenta = async () => {
    datos.clear();
    await abrir(<RegistroApoderado />);
    await fireEvent.changeText(screen.getByPlaceholderText('Correo'), 'p@ejemplo.cl');
    await fireEvent.changeText(
      screen.getByPlaceholderText('Contraseña (mínimo 8 caracteres)'),
      'clave-larga',
    );
    await fireEvent.changeText(screen.getByPlaceholderText('Repite la contraseña'), 'clave-larga');
    await fireEvent.press(screen.getAllByText('Crear cuenta').at(-1)!);
  };
  const YA_EXISTE = new ErrorApi(409, 'Ese correo ya tiene una cuenta.');

  it.each([
    ['ya estaba creada por un intento anterior', YA_EXISTE],
    ['se cortó la respuesta', SIN_RED],
    ['el servidor falló después de crearla', new ErrorApi(502, 'Algo salió mal.')],
  ])('si %s, entra con los mismos datos', async (_, error) => {
    llamada('registrarApoderado').mockRejectedValue(error);
    const ingresar = llamada('ingresarApoderado').mockResolvedValue({ token: 't' });
    llamada('estudiantesDelApoderado').mockResolvedValue([]);
    await crearCuenta();
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/apoderado/perfil'));
    expect(ingresar).toHaveBeenCalledWith('p@ejemplo.cl', 'clave-larga');
  });

  it('si la cuenta es de otra persona, muestra el error original', async () => {
    llamada('registrarApoderado').mockRejectedValue(YA_EXISTE);
    llamada('ingresarApoderado').mockRejectedValue(new ErrorApi(401, 'Contraseña incorrecta.'));
    await crearCuenta();
    expect(await screen.findByText(YA_EXISTE.message)).toBeTruthy();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it('un correo rechazado no intenta ingresar', async () => {
    llamada('registrarApoderado').mockRejectedValue(new ErrorApi(422, 'Revisa los datos.'));
    const ingresar = llamada('ingresarApoderado');
    await crearCuenta();
    expect(await screen.findByText('Revisa los datos.')).toBeTruthy();
    expect(ingresar).not.toHaveBeenCalled();
  });
});
