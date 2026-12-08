import * as SecureStore from 'expo-secure-store';
import { createContext, type ReactNode, useCallback, useContext, useEffect, useState } from 'react';

import { olvidarLeccionesVistas } from '@/sesion/leccionesVistas';

// Sesión en el dispositivo (RNF-S1): el token se guarda cifrado con expo-secure-store.
// También se recuerdan los perfiles de estudiante que entraron en este teléfono (solo id,
// alias y curso) para que el niño elija su perfil sin escribir un correo y entre con su PIN
// (RF-A3). Una cuenta tiene hasta 3 estudiantes (RF-A1). Se recuerda además el correo del
// apoderado, para que al volver al panel solo escriba su contraseña.

export type Rol = 'apoderado' | 'estudiante';
export type PerfilRecordado = { id: string; alias: string; curso: number };

// `desde`: cuándo se inició la sesión (ms). Sirve para abrir el panel sin contraseña solo poco
// después de que el apoderado ingresó o creó la cuenta (panelSinContrasena).
type Sesion = { token: string; rol: Rol; desde?: number };

// Minutos tras ingresar o crear la cuenta en que el apoderado entra al panel desde el acceso sin
// volver a escribir su contraseña. Después la pide, aunque el token siga vigente.
export const MINUTOS_PANEL_SIN_CONTRASENA = 15;

export function panelSinContrasena(sesion: Sesion | null, ahora = Date.now()) {
  return (
    sesion?.rol === 'apoderado' &&
    sesion.desde !== undefined &&
    ahora - sesion.desde < MINUTOS_PANEL_SIN_CONTRASENA * 60_000
  );
}

type ValorSesion = {
  cargando: boolean;
  sesion: Sesion | null;
  perfiles: PerfilRecordado[];
  correo: string | null;
  iniciar: (token: string, rol: Rol) => Promise<void>;
  cerrar: () => Promise<void>;
  recordarPerfil: (perfil: PerfilRecordado) => Promise<void>;
  recordarPerfiles: (lista: PerfilRecordado[]) => Promise<void>;
  recordarCorreo: (correo: string) => Promise<void>;
  olvidarDispositivo: () => Promise<void>;
};

const CLAVE_SESION = 'tutor.sesion';
const CLAVE_PERFILES = 'tutor.perfiles';
const CLAVE_CORREO = 'tutor.correo';

const leerJson = async <T,>(clave: string, porDefecto: T): Promise<T> => {
  try {
    const texto = await SecureStore.getItemAsync(clave);
    return texto ? (JSON.parse(texto) as T) : porDefecto;
  } catch {
    return porDefecto;
  }
};

const ContextoSesion = createContext<ValorSesion | null>(null);

export function ProveedorSesion({ children }: { children: ReactNode }) {
  const [cargando, setCargando] = useState(true);
  const [sesion, setSesion] = useState<Sesion | null>(null);
  const [perfiles, setPerfiles] = useState<PerfilRecordado[]>([]);
  const [correo, setCorreo] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      leerJson<Sesion | null>(CLAVE_SESION, null),
      leerJson<PerfilRecordado[]>(CLAVE_PERFILES, []),
      SecureStore.getItemAsync(CLAVE_CORREO).catch(() => null),
    ]).then(([s, p, c]) => {
      setSesion(s);
      setPerfiles(p);
      setCorreo(c);
      setCargando(false);
    });
  }, []);

  const iniciar = useCallback(async (token: string, rol: Rol) => {
    const nueva = { token, rol, desde: Date.now() };
    await SecureStore.setItemAsync(CLAVE_SESION, JSON.stringify(nueva));
    setSesion(nueva);
  }, []);

  const cerrar = useCallback(async () => {
    await SecureStore.deleteItemAsync(CLAVE_SESION);
    setSesion(null);
  }, []);

  const recordarPerfil = useCallback(
    async (perfil: PerfilRecordado) => {
      const lista = [perfil, ...perfiles.filter((p) => p.id !== perfil.id)];
      await SecureStore.setItemAsync(CLAVE_PERFILES, JSON.stringify(lista));
      setPerfiles(lista);
    },
    [perfiles],
  );

  // Reemplaza los perfiles recordados por los de la cuenta, tal como los da el servidor: así
  // desaparecen los que ya no existen y aparecen los creados desde otro teléfono.
  const recordarPerfiles = useCallback(async (lista: PerfilRecordado[]) => {
    await SecureStore.setItemAsync(CLAVE_PERFILES, JSON.stringify(lista));
    setPerfiles(lista);
  }, []);

  const recordarCorreo = useCallback(async (nuevo: string) => {
    await SecureStore.setItemAsync(CLAVE_CORREO, nuevo);
    setCorreo(nuevo);
  }, []);

  // "Usar otra cuenta": el teléfono olvida la sesión, el correo y los perfiles recordados. Solo
  // borra lo guardado en este dispositivo; la cuenta y los estudiantes siguen en el servidor.
  const olvidarDispositivo = useCallback(async () => {
    await Promise.all([
      SecureStore.deleteItemAsync(CLAVE_SESION),
      SecureStore.deleteItemAsync(CLAVE_PERFILES),
      SecureStore.deleteItemAsync(CLAVE_CORREO),
      ...perfiles.map((p) => olvidarLeccionesVistas(p.id)),
    ]);
    setSesion(null);
    setPerfiles([]);
    setCorreo(null);
  }, [perfiles]);

  return (
    <ContextoSesion.Provider
      value={{
        cargando,
        sesion,
        perfiles,
        correo,
        iniciar,
        cerrar,
        recordarPerfil,
        recordarPerfiles,
        recordarCorreo,
        olvidarDispositivo,
      }}
    >
      {children}
    </ContextoSesion.Provider>
  );
}

export function useSesion(): ValorSesion {
  const valor = useContext(ContextoSesion);
  if (!valor) throw new Error('useSesion debe usarse dentro de ProveedorSesion');
  return valor;
}
