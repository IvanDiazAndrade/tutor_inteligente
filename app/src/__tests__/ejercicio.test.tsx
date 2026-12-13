import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';
import { router } from 'expo-router';
import * as SecureStore from 'expo-secure-store';

import { api, type EjercicioServido, ErrorApi } from '@/api/cliente';
import PantallaEjercicio from '@/app/ejercicio';
import { ProveedorSesion } from '@/sesion/SesionContext';
import { ProveedorVoz } from '@/voz/VozContext';

jest.mock('expo-router', () => {
  const { Text } = jest.requireActual('react-native');
  return {
    router: { back: jest.fn(), push: jest.fn() },
    useLocalSearchParams: () => ({ unidad: '5B-OA4' }),
    useNavigation: () => ({ isFocused: () => true }),
    Redirect: ({ href }: { href: string }) => <Text>{`redirige a ${href}`}</Text>,
  };
});
jest.mock('expo-speech', () => ({
  getAvailableVoicesAsync: jest.fn(async () => [{ identifier: 'a', language: 'es-US' }]),
  speak: jest.fn(),
  stop: jest.fn(async () => {}),
}));

const { datos } = SecureStore as unknown as { datos: Map<string, string> };
const AVISO = /Octavio está descansando: hoy te ayuda con sus pistas de siempre\./;
const EJERCICIO: EjercicioServido = {
  servidoId: 's1',
  unidadId: '5B-OA4',
  unidadDescripcion: 'Dividir con resto',
  nivel: 2,
  enunciado: 'Calcula 24 : 6.',
  representacion: null,
  formatoRespuesta: 'numerico',
  valores: null,
  entradaMixta: false,
  pistasRestantes: 3,
};

const llamada = <K extends keyof typeof api>(nombre: K) =>
  jest.spyOn(api, nombre) as unknown as jest.Mock;

const abrir = async () => {
  await render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } })}
    >
      <ProveedorSesion>
        <ProveedorVoz>
          <PantallaEjercicio />
        </ProveedorVoz>
      </ProveedorSesion>
    </QueryClientProvider>,
  );
  await act(async () => {});
};

beforeEach(() => {
  datos.clear();
  datos.set('tutor.sesion', JSON.stringify({ token: 't', rol: 'estudiante' }));
  jest.spyOn(console, 'error').mockImplementation(() => {});
  llamada('perfilEstudiante').mockResolvedValue({ id: '1', puntajeTotal: 0 });
  llamada('lecciones').mockResolvedValue([]);
});
afterEach(() => jest.restoreAllMocks());

describe('primer ejercicio', () => {
  it('tras un fallo de red ofrece reintentar, y al resultar lo muestra', async () => {
    const servir = llamada('servirEjercicio').mockRejectedValueOnce(new ErrorApi(0, 'Sin red.'));
    await abrir();
    expect(screen.getByText('Sin red.')).toBeTruthy();

    servir.mockResolvedValue(EJERCICIO);
    await fireEvent.press(screen.getByText('Reintentar'));
    expect(await screen.findByText('Responder')).toBeTruthy();
    expect(screen.queryByText('Reintentar')).toBeNull();
  });

  it('si la unidad no tiene ejercicios no ofrece reintentar, solo volver', async () => {
    llamada('servirEjercicio').mockRejectedValue(new ErrorApi(404, 'Todavía no hay ejercicios.'));
    await abrir();
    expect(screen.getByText('Todavía no hay ejercicios.')).toBeTruthy();
    expect(screen.queryByText('Reintentar')).toBeNull();
    await fireEvent.press(screen.getByText('Volver'));
    expect(router.back).toHaveBeenCalled();
  });

  it('con la sesión vencida vuelve al acceso', async () => {
    llamada('servirEjercicio').mockRejectedValue(new ErrorApi(401, 'Hay que iniciar sesión.'));
    await abrir();
    expect(await screen.findByText('redirige a /')).toBeTruthy();
  });
});

describe('aviso de modo local', () => {
  const pista = (degradado: boolean) => ({
    numero: 1,
    mensaje: 'Pista 1: piensa.',
    pistasRestantes: 2,
    degradado,
  });

  it('aparece mientras el tutor responde sin el LLM y se va cuando vuelve', async () => {
    llamada('servirEjercicio').mockResolvedValue(EJERCICIO);
    const pedir = llamada('pedirPista').mockResolvedValueOnce(pista(true));
    await abrir();
    expect(screen.queryByText(AVISO)).toBeNull();

    await fireEvent.press(screen.getByText('💡 Pista (quedan 3)'));
    expect(await screen.findByText(AVISO)).toBeTruthy();

    pedir.mockResolvedValueOnce(pista(false));
    await fireEvent.press(screen.getByText('💡 Pista (quedan 2)'));
    expect(await screen.findByText('Pista 1: piensa.')).toBeTruthy();
    expect(screen.queryByText(AVISO)).toBeNull();
  });
});

// expo-router crea una pantalla por cada archivo de src/app: una prueba ahí rompería la app.
it('no hay pruebas dentro de src/app', () => {
  const { readdirSync } = jest.requireActual('fs');
  const archivos: string[] = readdirSync('src/app', { recursive: true });
  expect(archivos.filter((a) => /test|__/.test(a))).toEqual([]);
});
