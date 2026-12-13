import { act, fireEvent, render, screen } from '@testing-library/react-native';
import * as SplashScreen from 'expo-splash-screen';

import { PantallaDeError } from '@/components/PantallaDeError';

jest.mock('expo-splash-screen', () => ({ hideAsync: jest.fn(async () => {}) }));

it('si una pantalla falla, lo registra, quita la portada y permite reintentar', async () => {
  const consola = jest.spyOn(console, 'error').mockImplementation(() => {});
  const error = new Error('undefined is not an object');
  const retry = jest.fn(async () => {});
  await render(<PantallaDeError error={error} retry={retry} />);
  await act(async () => {});

  expect(screen.getByText('Algo salió mal.')).toBeTruthy();
  expect(consola).toHaveBeenCalledWith('[pantalla]', error);
  expect(SplashScreen.hideAsync).toHaveBeenCalled();
  await fireEvent.press(screen.getByText('Reintentar'));
  expect(retry).toHaveBeenCalled();
  consola.mockRestore();
});
