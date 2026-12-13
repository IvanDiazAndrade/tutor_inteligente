import * as SecureStore from 'expo-secure-store';
import * as Speech from 'expo-speech';
import { createContext, type ReactNode, useContext, useEffect, useState } from 'react';
import { AccessibilityInfo, AppState } from 'react-native';

import { registrarError } from '@/errores';
import { vocesEnEspanol } from '@/voz/voces';

const CLAVE = 'voz-octavio';
// Cuánto se espera a que arranque el motor de voz antes de darlo por perdido.
const INTENTOS = 5;
const ESPERA_MS = 1000;

type ValorVoz = {
  activa: boolean | null; // null: todavía no se sabe
  disponible: boolean; // false: el teléfono no tiene voz en español
  alternar: () => void;
};

const ContextoVoz = createContext<ValorVoz | null>(null);

// El interruptor de la voz de Octavio, uno solo para toda la app: la lección se abre sobre el
// ejercicio, y silenciarlo en una tiene que silenciarlo en la otra. Se recuerda en el teléfono y
// parte encendido, salvo que se use un lector de pantalla (ya lee el texto y las dos voces se
// taparían).
export function ProveedorVoz({ children }: { children: ReactNode }) {
  const [encendida, setEncendida] = useState<boolean | null>(null);
  const [disponible, setDisponible] = useState(true);

  useEffect(() => {
    let montado = true;
    Promise.all([
      SecureStore.getItemAsync(CLAVE).catch((e) => {
        registrarError('leer la preferencia de voz', e);
        return null;
      }),
      AccessibilityInfo.isScreenReaderEnabled().catch(() => false),
    ]).then(([guardada, lector]) => {
      if (montado) setEncendida(guardada ? guardada === 'si' : !lector);
    });

    let reloj: ReturnType<typeof setTimeout>;
    const buscarVoz = async (intento = 1) => {
      let error: unknown = 'no hay voces en español';
      const voces = await vocesEnEspanol().catch((e) => {
        error = e;
        return null;
      });
      if (!montado) return;
      if (voces === null && intento < INTENTOS) {
        reloj = setTimeout(() => buscarVoz(intento + 1), ESPERA_MS);
        return;
      }
      const hay = voces !== null && voces.length > 0;
      if (!hay) registrarError('voz de Octavio', error);
      setDisponible(hay);
    };
    buscarVoz();

    const escucha = AppState.addEventListener('change', (estado) => {
      if (estado === 'active') {
        clearTimeout(reloj);
        buscarVoz(); // pudo instalar una voz mientras tanto
      } else Speech.stop().catch(() => {}); // al salir de la app, Octavio se calla
    });
    return () => {
      montado = false;
      clearTimeout(reloj);
      escucha.remove();
    };
  }, []);

  const alternar = () => {
    const nueva = !encendida;
    setEncendida(nueva);
    SecureStore.setItemAsync(CLAVE, nueva ? 'si' : 'no').catch((e) =>
      registrarError('guardar la preferencia de voz', e),
    );
  };

  // Sin voz no se espera a que hable: los textos aparecen a su ritmo normal.
  const activa = encendida && disponible;
  return <ContextoVoz value={{ activa, disponible, alternar }}>{children}</ContextoVoz>;
}

export function usePreferenciaVoz(): ValorVoz {
  const valor = useContext(ContextoVoz);
  if (!valor) throw new Error('useVoz debe usarse dentro de ProveedorVoz');
  return valor;
}
