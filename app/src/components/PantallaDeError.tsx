import * as SplashScreen from 'expo-splash-screen';
import { useEffect } from 'react';

import { EstadoConsulta } from '@/components/EstadoConsulta';
import { registrarError } from '@/errores';

// Lo que se ve si una pantalla falla al dibujarse (expo-router la usa como ErrorBoundary): sin
// esto, la app se cierra.
export function PantallaDeError({ error, retry }: { error: Error; retry: () => Promise<void> }) {
  useEffect(() => {
    registrarError('pantalla', error);
    SplashScreen.hideAsync(); // si falló al partir, la portada seguiría tapando todo
  }, [error]);
  return <EstadoConsulta texto="Algo salió mal." esTablet={false} onReintentar={retry} />;
}
