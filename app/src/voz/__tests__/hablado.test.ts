import { hablado } from '@/voz/hablado';

describe('hablado', () => {
  it.each([
    ['4.205', '4205'],
    ['$2.500', '2500 pesos'],
    ['$ 500', '500 pesos'],
    ['0,5', '0 coma 5'],
    ['2,05', '2 coma cero 5'],
    ['3/4', '3 cuartos'],
    ['1/2', 'un medio'],
    ['2 1/3', '2 enteros y un tercio'],
    ['7/15', '7 sobre 15'],
    ['24 : 6 = 4', '24 dividido en 6 es igual a 4'],
    ['Divide 24 : 6', 'Divide 24 en 6'],
    ['6500 ÷ 2', '6500 dividido en 2'],
    ['6500÷2', '6500 dividido en 2'],
    ['Divide 24 ÷ 6', 'Divide 24 en 6'],
    ['9/12 - 4/12', '9 doceavos menos 4 doceavos'],
    ['9/12 − 4/12', '9 doceavos menos 4 doceavos'],
    ['$5.000 - $3.340', '5000 pesos menos 3340 pesos'],
    ['(4 + 6) - 3', '(4 más 6) menos 3'],
    ['3 × 4 < 15', '3 por 4 es menor que 15'],
  ])('%s → %s', (escrito, dicho) => {
    expect(hablado(escrito)).toBe(dicho);
  });

  it.each([
    'Piensa - con calma',
    'un problema físico-matemático',
    'Paso 1: suma',
    'unas 2-3 veces',
  ])('un guion que no resta y unos dos puntos que no dividen quedan igual: %s', (texto) => {
    expect(hablado(texto)).toBe(texto);
  });
});
