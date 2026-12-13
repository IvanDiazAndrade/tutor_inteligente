import { act, fireEvent, render, screen } from '@testing-library/react-native';
import * as SecureStore from 'expo-secure-store';
import * as Speech from 'expo-speech';
import { useEffect } from 'react';

import { BotonesVoz } from '@/components/BotonesVoz';
import { useVoz } from '@/voz/useVoz';
import { ProveedorVoz } from '@/voz/VozContext';

jest.mock('expo-speech', () => ({
  getAvailableVoicesAsync: jest.fn(),
  speak: jest.fn(),
  stop: jest.fn(async () => {}),
}));

const voces = Speech.getAvailableVoicesAsync as jest.Mock;
const EN_ESPANOL = [{ identifier: 'a', language: 'es-US' }];
const { datos } = SecureStore as unknown as { datos: Map<string, string> };

// Como la lección y el ejercicio: dos pantallas montadas a la vez, cada una con su botón.
function Pantalla({ texto }: { texto?: string }) {
  const { activa, alternar, disponible, decir } = useVoz();
  useEffect(() => {
    if (activa && texto) return decir(texto);
  }, [activa, texto, decir]);
  return <BotonesVoz activa={activa} disponible={disponible} onAlternar={alternar} />;
}

const montar = async (texto?: string) => {
  await render(
    <ProveedorVoz>
      <Pantalla texto={texto} />
      <Pantalla />
    </ProveedorVoz>,
  );
  await act(async () => jest.advanceTimersByTimeAsync(10_000));
};

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.useFakeTimers();
  jest.clearAllMocks();
  datos.clear();
  voces.mockResolvedValue(EN_ESPANOL);
});
afterEach(() => jest.useRealTimers());

it('silenciar en una pantalla silencia también la que está debajo', async () => {
  await montar();
  expect(screen.getAllByLabelText('Silenciar a Octavio')).toHaveLength(2);
  await fireEvent.press(screen.getAllByLabelText('Silenciar a Octavio')[0]);
  expect(screen.getAllByLabelText('Escuchar a Octavio')).toHaveLength(2);
  expect(datos.get('voz-octavio')).toBe('no');
});

it('recuerda que estaba en silencio', async () => {
  datos.set('voz-octavio', 'no');
  await montar('Hola.');
  expect(screen.getAllByLabelText('Escuchar a Octavio')).toHaveLength(2);
  expect(Speech.speak).not.toHaveBeenCalled();
});

it('con voz en español, habla', async () => {
  await montar('Hola.');
  expect(Speech.speak).toHaveBeenCalledWith('Hola.', expect.objectContaining({ voice: 'a' }));
});

it('sin voz en español lo dice y no intenta hablar', async () => {
  voces.mockResolvedValue([{ identifier: 'b', language: 'en-US' }]);
  await montar('Hola.');
  const botones = screen.getAllByLabelText('Este teléfono no tiene voz en español');
  expect(botones).toHaveLength(2);
  expect(botones[0]).toBeDisabled();
  expect(Speech.speak).not.toHaveBeenCalled();
});

it('sin motor de voz termina por darlo por perdido', async () => {
  voces.mockResolvedValue([]);
  await montar();
  expect(screen.getAllByLabelText('Este teléfono no tiene voz en español')).toHaveLength(2);
  expect(voces).toHaveBeenCalledTimes(5);
});

it('espera a que el motor de voz arranque antes de darlo por perdido', async () => {
  voces.mockResolvedValueOnce([]).mockRejectedValueOnce(new Error('sin motor'));
  await montar();
  expect(screen.getAllByLabelText('Silenciar a Octavio')).toHaveLength(2);
});
