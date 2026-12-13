/* global jest */
// Almacenamiento del teléfono en memoria. Cada prueba puede hacerlo fallar con mockRejectedValue.
jest.mock('expo-secure-store', () => {
  const datos = new Map();
  return {
    datos,
    getItemAsync: jest.fn(async (clave) => datos.get(clave) ?? null),
    setItemAsync: jest.fn(async (clave, valor) => void datos.set(clave, valor)),
    deleteItemAsync: jest.fn(async (clave) => void datos.delete(clave)),
  };
});
