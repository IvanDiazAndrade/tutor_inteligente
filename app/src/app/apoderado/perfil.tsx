import { useQueryClient } from '@tanstack/react-query';
import { router, useLocalSearchParams } from 'expo-router';
import { useRef, useState } from 'react';
import { Alert, Pressable, ScrollView, Text, View } from 'react-native';
import { KeyboardAvoidingView } from 'react-native-keyboard-controller';
import { SafeAreaView } from 'react-native-safe-area-context';

import { api, ErrorApi, mensajeDeError, type PerfilEstudiante } from '@/api/cliente';
import { BotonPrimario } from '@/components/BotonPrimario';
import { CampoTexto } from '@/components/CampoTexto';
import { EstadoConsulta } from '@/components/EstadoConsulta';
import { Octavio } from '@/components/Octavio';
import { registrarError } from '@/errores';
import { Protegida } from '@/sesion/Protegida';
import { crearSinDuplicar } from '@/sesion/reintentos';
import { useSesion } from '@/sesion/SesionContext';
import { useConsulta } from '@/sesion/useConsulta';

const CURSOS = [4, 5, 6] as const;

// Crear o editar el perfil de un estudiante (CU-9; RF-A1, A3, A4, A5): solo alias, curso y un
// PIN corto propio de cada estudiante (hasta 3 por cuenta). No se piden nombre completo, RUT, colegio ni fecha de nacimiento (RNF-S2).
// Al editar, el PIN vacío se mantiene, y cambiar de curso conserva el historial (RF-A4). También
// se puede borrar el perfil con todo su historial, previa confirmación (RF-A6).
function FormularioPerfil({
  existente,
  conocidos,
  puedeVolver,
  alAcceso,
}: {
  existente: PerfilEstudiante | null;
  conocidos: PerfilEstudiante[]; // los de la cuenta al abrir el formulario
  puedeVolver: boolean; // ya hay otros estudiantes: se puede volver al panel sin guardar
  alAcceso: boolean; // se llegó desde "+ Agregar estudiante" en el acceso: se vuelve ahí
}) {
  const { sesion, cerrar, perfiles, recordarPerfil, recordarPerfiles } = useSesion();
  const consultas = useQueryClient();
  const editando = existente !== null;
  const [alias, setAlias] = useState(existente?.alias ?? '');
  const [curso, setCurso] = useState<number | null>(existente?.curso ?? null);
  const [pin, setPin] = useState('');
  const [pinRepetido, setPinRepetido] = useState('');
  const [aviso, setAviso] = useState('');
  const [enviando, setEnviando] = useState(false);
  const incierto = useRef(false); // no se sabe si el intento anterior alcanzó a crear el perfil

  // Con 401 la sesión venció: al cerrarla, Protegida lleva al ingreso.
  const alFallar = async (accion: string, e: unknown) => {
    if (e instanceof ErrorApi && e.estado === 401) await cerrar();
    else setAviso(mensajeDeError(accion, e));
  };
  // Lo que sigue a un cambio ya hecho en el servidor: si el teléfono no puede recordarlo, no se
  // muestra como error, porque invitaría a repetirlo. La próxima vez que ingrese se actualiza.
  const recordar = (guardado: Promise<void>) =>
    guardado.catch((e) => registrarError('recordar los perfiles', e));

  const soloDigitos = (v: string) => v.replace(/\D/g, '').slice(0, 4);

  const crear = async () => {
    if (alias.trim().length === 0) return setAviso('Escribe cómo quiere que lo llamen.');
    if (curso === null) return setAviso('Elige el curso.');
    const cambiaPin = !editando || pin.length > 0 || pinRepetido.length > 0;
    if (cambiaPin && pin.length !== 4) return setAviso('El PIN debe tener 4 números.');
    if (cambiaPin && pin !== pinRepetido) return setAviso('Los PIN no coinciden.');
    setAviso('');
    setEnviando(true);
    try {
      const datos = { alias: alias.trim(), curso, ...(cambiaPin ? { pin } : {}) };
      const perfil = existente
        ? await api.editarEstudiante(sesion!.token, existente.id, datos)
        : await crearSinDuplicar(sesion!.token, { ...datos, pin }, conocidos, incierto);
      await recordar(recordarPerfil({ id: perfil.id, alias: perfil.alias, curso: perfil.curso }));
      await consultas.invalidateQueries({ queryKey: ['panel-apoderado'] });
      await consultas.invalidateQueries({ queryKey: ['estudiantes-del-apoderado'] });
      // El primer estudiante de una cuenta nueva, y los que se agregan desde el acceso, llevan a
      // la pantalla de acceso, donde ya aparece su perfil; los demás vuelven al panel con ese
      // estudiante elegido.
      if (puedeVolver && !alAcceso)
        router.replace({ pathname: '/apoderado', params: { estudiante: perfil.id } });
      else router.replace('/');
    } catch (e) {
      await alFallar('guardar el perfil', e);
    } finally {
      setEnviando(false);
    }
  };

  const borrar = () => {
    if (!existente) return;
    Alert.alert(
      `¿Borrar el perfil de ${existente.alias}?`,
      'Se borrará todo su avance y sus logros. Esto no se puede deshacer.',
      [
        { text: 'Cancelar', style: 'cancel' },
        {
          text: 'Borrar',
          style: 'destructive',
          onPress: async () => {
            setAviso('');
            setEnviando(true);
            try {
              await api.borrarEstudiante(sesion!.token, existente.id);
              await recordar(recordarPerfiles(perfiles.filter((p) => p.id !== existente.id)));
              await consultas.invalidateQueries({ queryKey: ['estudiantes-del-apoderado'] });
              consultas.removeQueries({ queryKey: ['panel-apoderado'] });
              router.replace('/apoderado');
            } catch (e) {
              await alFallar('borrar el perfil', e);
              setEnviando(false);
            }
          },
        },
      ],
    );
  };

  return (
    <SafeAreaView className="flex-1 bg-fondo">
      <KeyboardAvoidingView behavior="padding" style={{ flex: 1 }}>
        <ScrollView
          contentContainerClassName="grow justify-center p-4"
          keyboardShouldPersistTaps="handled"
        >
          <View className="w-full max-w-[440px] gap-3 self-center rounded-[22px] bg-panel p-5">
            <View className="flex-row items-center gap-3">
              <Octavio tamano={56} conVarita />
              <Text className="flex-1 font-nunito-black text-lg text-tinta">
                {existente ? `Editar perfil de ${existente.alias}` : 'Nuevo estudiante'}
              </Text>
            </View>
            <Text className="font-nunito-bold text-sm text-apagado-oscuro">
              {editando
                ? 'Si cambia de curso, su avance se conserva. Deja el PIN en blanco para no cambiarlo.'
                : 'Solo pedimos un apodo y el curso. Con el PIN, el estudiante entra sin correo.'}
            </Text>
            <CampoTexto
              placeholder="Apodo (por ejemplo, Vale)"
              value={alias}
              onChangeText={setAlias}
              maxLength={30}
              autoCapitalize="words"
            />
            <View className="flex-row gap-2">
              {CURSOS.map((c) => (
                <Pressable
                  key={c}
                  accessibilityRole="radio"
                  accessibilityState={{ selected: curso === c }}
                  onPress={() => setCurso(c)}
                  className={`h-12 flex-1 items-center justify-center rounded-2xl border-[1.5px] ${
                    curso === c ? 'border-primario bg-primario' : 'border-borde bg-white'
                  }`}
                >
                  <Text
                    className={`font-nunito-black text-base ${
                      curso === c ? 'text-white' : 'text-tinta-tecla'
                    }`}
                  >
                    {c}° básico
                  </Text>
                </Pressable>
              ))}
            </View>
            <CampoTexto
              placeholder={editando ? 'PIN nuevo (opcional)' : 'PIN de 4 números'}
              value={pin}
              onChangeText={(v) => setPin(soloDigitos(v))}
              keyboardType="number-pad"
              secureTextEntry
            />
            <CampoTexto
              placeholder={editando ? 'Repite el PIN nuevo' : 'Repite el PIN'}
              value={pinRepetido}
              onChangeText={(v) => setPinRepetido(soloDigitos(v))}
              keyboardType="number-pad"
              secureTextEntry
              onSubmitEditing={crear}
            />
            {aviso !== '' && (
              <Text className="font-nunito-bold text-sm text-amber-700">{aviso}</Text>
            )}
            <View className="mt-1">
              <BotonPrimario
                titulo={enviando ? 'Guardando…' : editando ? 'Guardar cambios' : 'Crear perfil'}
                onPress={crear}
                deshabilitado={enviando}
              />
            </View>
            {puedeVolver && (
              <Pressable
                accessibilityRole="button"
                onPress={() => router.replace(alAcceso ? '/' : '/apoderado')}
                className="items-center py-2"
              >
                <Text className="font-nunito-extrabold text-[13px] text-primario-claro underline">
                  Volver sin guardar
                </Text>
              </Pressable>
            )}
            {!puedeVolver && (
              // Sin estudiantes no se llega al panel: la cuenta se puede borrar desde aquí.
              <Pressable
                accessibilityRole="button"
                accessibilityHint="Abre una pantalla que pide tu contraseña."
                onPress={() => router.push('/apoderado/cuenta')}
                className="items-center py-2"
              >
                <Text className="font-nunito-bold text-xs text-red-700 underline">
                  Borrar mi cuenta
                </Text>
              </Pressable>
            )}
            {existente && (
              <Pressable
                accessibilityRole="button"
                accessibilityHint="Borra el perfil y todo su avance. Pide confirmación."
                onPress={borrar}
                disabled={enviando}
                className="mt-2 items-center rounded-2xl border-[1.5px] border-red-300 py-3"
              >
                <Text className="font-nunito-extrabold text-sm text-red-700">
                  Borrar perfil de {existente.alias}
                </Text>
              </Pressable>
            )}
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

// Con ?id= se edita ese estudiante; sin él, se crea uno nuevo. Con ?volver=acceso se vuelve a
// la pantalla de acceso en vez del panel.
function CargarPerfil() {
  const { id, volver } = useLocalSearchParams<{ id?: string; volver?: string }>();
  const consulta = useConsulta('estudiantes-del-apoderado', api.estudiantesDelApoderado);
  if (consulta.isPending) return <EstadoConsulta texto="Cargando el perfil…" esTablet={false} />;
  if (consulta.isError) {
    return (
      <EstadoConsulta
        texto={consulta.error.message}
        esTablet={false}
        onReintentar={() => consulta.refetch()}
      />
    );
  }
  const existente = (id && consulta.data.find((e) => e.id === id)) || null;
  if (id && !existente) {
    // Se borró desde otro teléfono.
    return (
      <EstadoConsulta
        texto="Ese perfil ya no existe."
        esTablet={false}
        onReintentar={() => router.replace('/apoderado')}
        textoBoton="Volver"
      />
    );
  }
  return (
    <FormularioPerfil
      existente={existente}
      conocidos={consulta.data}
      puedeVolver={consulta.data.length > 0}
      alAcceso={volver === 'acceso'}
    />
  );
}

export default function PantallaPerfil() {
  return (
    <Protegida rol="apoderado">
      <CargarPerfil />
    </Protegida>
  );
}
