import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { Alert, Pressable, ScrollView, Text, View } from 'react-native';
import { KeyboardAvoidingView } from 'react-native-keyboard-controller';
import { SafeAreaView } from 'react-native-safe-area-context';

import { api, ErrorApi } from '@/api/cliente';
import { BotonPrimario } from '@/components/BotonPrimario';
import { CampoTexto } from '@/components/CampoTexto';
import { Encabezado } from '@/components/Encabezado';
import { entrarComoApoderado } from '@/sesion/entrarComoApoderado';
import { useSesion } from '@/sesion/SesionContext';

// Ingreso del apoderado con correo y contraseña (CU-1, RF-A1, RF-A2; mockup "Acceso", panel A).
// Si el teléfono ya recuerda el correo de la cuenta, solo se pide la contraseña. "Usar otra
// cuenta" hace que el teléfono olvide el correo y los perfiles (no borra nada del servidor).
// Con ?siguiente=agregar viene de "+ Agregar estudiante" en el acceso: tras la contraseña abre
// el formulario del perfil nuevo en vez del panel.
export default function IngresoApoderado() {
  const sesion = useSesion();
  const { siguiente } = useLocalSearchParams<{ siguiente?: string }>();
  const agregar = siguiente === 'agregar';
  const recordado = sesion.correo;
  const [escrito, setEscrito] = useState('');
  const correo = recordado ?? escrito;
  const [contrasena, setContrasena] = useState('');
  const [aviso, setAviso] = useState('');
  const [enviando, setEnviando] = useState(false);

  const entrar = async () => {
    if (!correo.includes('@') || contrasena.length === 0) {
      setAviso('Escribe tu correo y tu contraseña para continuar.');
      return;
    }
    setAviso('');
    setEnviando(true);
    try {
      const { token } = await api.ingresarApoderado(correo.trim(), contrasena);
      await entrarComoApoderado(
        token,
        correo.trim(),
        sesion,
        agregar
          ? { pathname: '/apoderado/perfil', params: { volver: 'acceso' } }
          : recordado
            ? '/apoderado'
            : '/',
      );
    } catch (e) {
      setAviso(e instanceof ErrorApi ? e.message : 'Algo salió mal. Intenta otra vez.');
    } finally {
      setEnviando(false);
    }
  };

  // Solo borra lo guardado en este teléfono: la cuenta, los estudiantes y su avance siguen en el
  // servidor y vuelven a aparecer al entrar otra vez con esa cuenta.
  const usarOtraCuenta = () =>
    Alert.alert(
      '¿Usar otra cuenta?',
      'Este teléfono olvidará tu correo y los perfiles de tus estudiantes. Nada se borra de tu cuenta: vuelven a aparecer cuando entres de nuevo.',
      [
        { text: 'Cancelar', style: 'cancel' },
        {
          text: 'Usar otra cuenta',
          onPress: () => {
            setContrasena('');
            setAviso('');
            sesion.olvidarDispositivo();
          },
        },
      ],
    );

  return (
    <SafeAreaView className="flex-1 bg-fondo">
      <KeyboardAvoidingView behavior="padding" style={{ flex: 1 }}>
        <ScrollView
          contentContainerClassName="grow justify-center p-4"
          keyboardShouldPersistTaps="handled"
        >
          <View className="w-full max-w-[440px] gap-3 self-center rounded-[22px] bg-panel p-5">
            <Encabezado />
            <Text className="mt-1 font-nunito-black text-lg text-tinta">
              {agregar
                ? 'Agregar estudiante'
                : recordado
                  ? 'Entrar al panel'
                  : 'Ingreso del apoderado'}
            </Text>
            {recordado ? (
              <View className="gap-0.5">
                <Text className="font-nunito-bold text-sm text-apagado-oscuro">
                  {agregar
                    ? 'Escribe tu contraseña para crear un nuevo perfil.'
                    : 'Escribe tu contraseña para ver el progreso.'}
                </Text>
                <Text className="font-nunito-extrabold text-base text-tinta">{recordado}</Text>
              </View>
            ) : (
              <CampoTexto
                placeholder="Correo"
                value={escrito}
                onChangeText={setEscrito}
                keyboardType="email-address"
                autoCapitalize="none"
                autoComplete="email"
              />
            )}
            <CampoTexto
              placeholder="Contraseña"
              value={contrasena}
              onChangeText={setContrasena}
              secureTextEntry
              autoComplete="password"
              autoFocus={recordado !== null}
              onSubmitEditing={entrar}
            />
            {aviso !== '' && (
              <Text className="font-nunito-bold text-sm text-amber-700">{aviso}</Text>
            )}
            <View className="mt-1">
              <BotonPrimario
                titulo={enviando ? 'Entrando…' : 'Entrar'}
                onPress={entrar}
                deshabilitado={enviando}
              />
            </View>
            {recordado ? (
              <Pressable
                accessibilityRole="button"
                onPress={usarOtraCuenta}
                className="items-center py-1"
              >
                <Text className="font-nunito-extrabold text-sm text-primario-claro underline">
                  ¿No eres tú? Usar otra cuenta
                </Text>
              </Pressable>
            ) : (
              <Pressable
                accessibilityRole="link"
                onPress={() => router.push('/apoderado/registro')}
                className="items-center py-1"
              >
                <Text className="font-nunito-extrabold text-sm text-primario-claro underline">
                  Crear cuenta
                </Text>
              </Pressable>
            )}
          </View>
          <Pressable
            accessibilityRole="button"
            onPress={() => (router.canGoBack() ? router.back() : router.replace('/'))}
            className="mt-4 items-center py-2"
          >
            <Text className="font-nunito-extrabold text-sm text-apagado-oscuro">
              ← Volver a ¿Quién va a practicar?
            </Text>
          </Pressable>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}
