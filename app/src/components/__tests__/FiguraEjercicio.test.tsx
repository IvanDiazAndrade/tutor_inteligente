import { fireEvent, render, screen } from '@testing-library/react-native';

import { FiguraEjercicio, type Representacion } from '@/components/FiguraEjercicio';

// Una app más antigua que el servidor puede recibir una figura que no conoce.
it('avisa que no puede mostrar la figura y ofrece otro ejercicio', async () => {
  const onOtro = jest.fn();
  const nueva = { tipo: 'cubo-3d', parametros: {} } as unknown as Representacion;
  await render(<FiguraEjercicio representacion={nueva} grande={false} onOtro={onOtro} />);
  expect(screen.getByText('No puedo mostrar este dibujo. Prueba otro ejercicio.')).toBeTruthy();
  await fireEvent.press(screen.getByText('Otro ejercicio'));
  expect(onOtro).toHaveBeenCalledTimes(1);
});

it.each([null, { tipo: 'valores-ordenar', parametros: { valores: ['1'] } } as Representacion])(
  'sin figura que dibujar no muestra nada: %j',
  async (representacion) => {
    await render(
      <FiguraEjercicio representacion={representacion} grande={false} onOtro={jest.fn()} />,
    );
    expect(screen.toJSON()).toBeNull();
  },
);
