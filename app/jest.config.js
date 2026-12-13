// Pruebas de la app: `npm test`. Viven en carpetas __tests__ dentro de src, pero nunca en src/app:
// expo-router convertiría cada archivo de ahí en una pantalla.
module.exports = {
  preset: 'jest-expo',
  moduleNameMapper: {
    '\\.css$': '<rootDir>/jest.vacio.js',
    '^@/assets/(.*)$': '<rootDir>/assets/$1',
    '^@/(.*)$': '<rootDir>/src/$1',
  },
  setupFiles: ['<rootDir>/jest.preparar.js'],
};
