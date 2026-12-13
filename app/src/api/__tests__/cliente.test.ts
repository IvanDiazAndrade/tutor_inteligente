import { api, ErrorApi, mensajeDeError, resolverUrl } from '@/api/cliente';
import { claveDe, soltarClave } from '@/api/claves';

const responder = (estado: number, cuerpo: string) =>
  jest.fn(async (..._: unknown[]) => ({
    ok: estado < 400,
    status: estado,
    text: async () => cuerpo,
  }));

const usar = (f: unknown) => {
  globalThis.fetch = f as typeof fetch;
};

async function errorDe(promesa: Promise<unknown>): Promise<ErrorApi> {
  const error = await promesa.then(
    () => null,
    (e) => e,
  );
  expect(error).toBeInstanceOf(ErrorApi);
  return error;
}

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  jest.restoreAllMocks();
  jest.useRealTimers();
});

describe('pedir', () => {
  it('devuelve los datos de una respuesta buena', async () => {
    usar(responder(200, '{"alias":"Vale"}'));
    await expect(api.perfilEstudiante('t')).resolves.toEqual({ alias: 'Vale' });
  });

  it('un 204 no trae cuerpo', async () => {
    usar(responder(204, ''));
    await expect(api.borrarEstudiante('t', '1')).resolves.toBeUndefined();
  });

  it('muestra el mensaje del servidor', async () => {
    usar(responder(409, '{"detail":"Ya usaste todas las pistas."}'));
    const e = await errorDe(api.pedirPista('t', '1'));
    expect([e.estado, e.message]).toEqual([409, 'Ya usaste todas las pistas.']);
  });

  it('resume los errores de validación', async () => {
    usar(responder(422, '{"detail":[{"msg":"Field required"}]}'));
    const e = await errorDe(api.pedirPista('t', '1'));
    expect([e.estado, e.message]).toEqual([422, 'Revisa los datos ingresados.']);
  });

  it('un error del servidor sin JSON conserva su código', async () => {
    usar(responder(502, '<html>Bad Gateway</html>'));
    const e = await errorDe(api.pedirPista('t', '1'));
    expect([e.estado, e.message]).toEqual([502, 'Algo salió mal. Intenta otra vez.']);
  });

  // El wifi de un hotel o un colegio responde 200 con su propia página.
  it.each(['<html>Acepta las condiciones</html>', ''])(
    'un 200 que no es de la API se trata como falta de conexión: %p',
    async (cuerpo) => {
      usar(responder(200, cuerpo));
      const e = await errorDe(api.perfilEstudiante('t'));
      expect(e.estado).toBe(0);
      expect(e.message).toContain('No pudimos conectar');
    },
  );

  it('si el cuerpo no termina de llegar, se rinde al cumplirse el plazo', async () => {
    jest.useFakeTimers();
    usar((_: string, { signal }: { signal?: AbortSignal }) =>
      Promise.resolve({
        ok: true,
        status: 200,
        text: () =>
          new Promise((_, rechazar) =>
            signal?.addEventListener('abort', () => rechazar(new Error('cortado'))),
          ),
      }),
    );
    const pendiente = errorDe(api.perfilEstudiante('t'));
    await jest.advanceTimersByTimeAsync(20_000);
    expect((await pendiente).estado).toBe(0);
  });

  it('anota la causa de una falla de red, que el usuario no ve', async () => {
    const causa = new TypeError('Network request failed');
    usar(jest.fn().mockRejectedValue(causa));
    await errorDe(api.perfilEstudiante('t'));
    expect(console.error).toHaveBeenCalledWith('[GET /estudiante/perfil]', causa);
  });
});

describe('reintentos', () => {
  const claveEnviada = (f: jest.Mock, n: number) => f.mock.calls[n][1].headers['Idempotency-Key'];

  it('repite la clave si no se sabe qué pasó, y la cambia tras una respuesta', async () => {
    const f = jest
      .fn()
      .mockRejectedValueOnce(new Error('sin red'))
      // Un portal cautivo tampoco dice si el servidor recibió la acción.
      .mockImplementationOnce(responder(200, '<html></html>'))
      .mockImplementation(responder(200, '{}'));
    usar(f);
    await errorDe(api.pedirPista('t', 'reintento'));
    await errorDe(api.pedirPista('t', 'reintento'));
    await api.pedirPista('t', 'reintento');
    await api.pedirPista('t', 'reintento');
    expect(claveEnviada(f, 0)).toMatch(/^[\w-]{8,64}$/);
    expect(claveEnviada(f, 1)).toBe(claveEnviada(f, 0));
    expect(claveEnviada(f, 2)).toBe(claveEnviada(f, 0));
    expect(claveEnviada(f, 3)).not.toBe(claveEnviada(f, 0));
  });

  it('claveDe se mantiene hasta soltarla', () => {
    const primera = claveDe('a');
    expect(claveDe('a')).toBe(primera);
    expect(claveDe('b')).not.toBe(primera);
    soltarClave('a');
    expect(claveDe('a')).not.toBe(primera);
  });
});

describe('resolverUrl', () => {
  it('sin URL usa el emulador solo en desarrollo', () => {
    expect(resolverUrl(undefined, true)).toBe('http://10.0.2.2:8000');
    expect(() => resolverUrl(undefined, false)).toThrow('EXPO_PUBLIC_API_URL');
    expect(() => resolverUrl('', false)).toThrow('EXPO_PUBLIC_API_URL');
  });

  it('respeta la configurada', () => {
    expect(resolverUrl('https://api.ejemplo.cl', false)).toBe('https://api.ejemplo.cl');
    expect(resolverUrl('https://api.ejemplo.cl', true)).toBe('https://api.ejemplo.cl');
  });
});

describe('mensajeDeError', () => {
  it('un error de la API ya trae su mensaje', () => {
    expect(mensajeDeError('prueba', new ErrorApi(409, 'Ya terminó.'))).toBe('Ya terminó.');
    expect(console.error).not.toHaveBeenCalled();
  });

  it('cualquier otro se anota y se explica en simple', () => {
    const error = new TypeError('undefined is not a function');
    expect(mensajeDeError('prueba', error)).toBe('Algo salió mal. Intenta otra vez.');
    expect(console.error).toHaveBeenCalledWith('[prueba]', error);
  });
});
