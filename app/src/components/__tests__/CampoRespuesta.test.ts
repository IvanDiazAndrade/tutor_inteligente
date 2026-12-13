import { aplicar, armar, FRACCION, MIXTO, NUMERO } from '@/components/CampoRespuesta';
import type { Tecla } from '@/components/TecladoMatematico';

const escribir = (casillas: typeof NUMERO, ...teclas: string[]) =>
  teclas.reduce((e, t) => aplicar(e, t as Tecla, casillas), {
    valores: casillas.map(() => ''),
    activa: 0,
  });

describe('armar', () => {
  it.each([
    [['0,75'], 'numerico', false, '0,75'],
    [['3', '4'], 'fraccion', false, '3/4'],
    [['2', '1', '3'], 'fraccion', true, '2 1/3'],
    [['4', '', ''], 'fraccion', true, '4'],
    [['', '3', '4'], 'fraccion', true, '3/4'],
    [['', ''], 'fraccion', false, ''],
    [['', '', ''], 'fraccion', true, ''],
    // Incompletas: el servidor explica qué falta, sin contarlas como intento.
    [['3', ''], 'fraccion', false, '3/'],
    [['', '4'], 'fraccion', false, '/4'],
    [['', '3', ''], 'fraccion', true, '3/'],
    [['2', '', '4'], 'fraccion', true, '2 /4'],
  ] as const)('%j en %s (mixto: %s) → %s', (valores, formato, mixto, esperado) => {
    expect(armar([...valores], formato, mixto)).toBe(esperado);
  });
});

describe('aplicar', () => {
  it('escribe, sin ceros a la izquierda y con una sola coma', () => {
    expect(escribir(NUMERO, '0', '7').valores).toEqual(['7']);
    expect(escribir(NUMERO, ',', '5', ',', '2').valores).toEqual(['0,52']);
    expect(escribir(FRACCION, '1', ',').valores).toEqual(['1', '']);
  });

  it('avanza, retrocede y no se sale de las casillas', () => {
    expect(escribir(MIXTO, '2', 'siguiente', '1', 'siguiente', '3', 'siguiente')).toEqual({
      valores: ['2', '1', '3'],
      activa: 2,
    });
    expect(escribir(FRACCION, 'anterior').activa).toBe(0);
  });

  it('borrar en una casilla vacía vuelve a la anterior', () => {
    const e = escribir(FRACCION, '1', '2', 'borrar', 'siguiente', 'borrar');
    expect(e).toEqual({ valores: ['1', ''], activa: 0 });
  });

  it('respeta el largo de la casilla', () => {
    expect(escribir(FRACCION, ...'123456').valores[0]).toBe('1234');
  });
});
