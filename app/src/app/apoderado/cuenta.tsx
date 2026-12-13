import { useQueryClient } from '@tanstack/react-query';
import { router } from 'expo-router';
import { useState } from 'react';
import { Alert, Pressable, ScrollView, Text, View } from 'react-native';
import { KeyboardAvoidingView } from 'react-native-keyboard-controller';
import { SafeAreaView } from 'react-native-safe-area-context';

import { api, ErrorApi, mensajeDeError } from '@/api/cliente';
import { CampoTexto } from '@/components/CampoTexto';
import { Protegida } from '@/sesion/Protegida';
import { useSesion } from '@/sesion/SesionContext';

// Borrar la cuenta del apoderado con sus estudiantes y todo su avance (Ley 21.719). Pide la
// contraseña aunque haya sesión, porque el teléfono puede estar en manos del niño, y además una
// confirmación.
function BorrarCuenta() {
  const { sesion, cerrar, olvidarDispositivo } = useSesion();
  const consultas = useQueryClient();
  const [contrasena, setContrasena] = useState('');
  const [aviso, setAviso] = useState('');
  const [enviando, setEnviando] = useState(false);

  const borrar = async () => {
    setEnviando(true);
    try {
      await api.borrarCuenta(sesion!.token, contrasena);
      router.replace('/'); // antes de olvidar: sin sesión, esta pantalla lleva al ingreso
      await olvidarDispositivo();
      consultas.clear();
    } catch (e) {
      if (e instanceof ErrorApi && e.estado === 401) return cerrar(); // Protegida lleva al ingreso
      setAviso(mensajeDeError('borrar la cuenta', e));
      setEnviando(false);
    }
  };

  const confirmar = () => {
    if (contrasena.length === 0) return setAviso('Escribe tu contraseña para continuar.');
    setAviso('');
    Alert.alert(
      '¿Borrar tu cuenta?',
      'Se borrarán tu cuenta, los perfiles y todo su avance. Esto no se puede deshacer.',
      [
        { text: 'Cancelar', style: 'cancel' },
        { text: 'Borrar todo', style: 'destructive', onPress: borrar },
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
            <Text className="font-nunito-black text-lg text-tinta">Borrar mi cuenta</Text>
            <Text className="font-nunito-bold text-sm text-apagado-oscuro">
              Se borrarán tu cuenta, los perfiles y todo su avance. Esto no se puede deshacer.
            </Text>
            <CampoTexto
              placeholder="Tu contraseña"
              value={contrasena}
              onChangeText={setContrasena}
              secureTextEntry
              autoCapitalize="none"
              autoComplete="password"
            />
            {aviso !== '' && (
              <Text className="font-nunito-bold text-sm text-amber-700">{aviso}</Text>
            )}
            <Pressable
              accessibilityRole="button"
              accessibilityHint="Pide confirmación antes de borrar."
              onPress={confirmar}
              disabled={enviando}
              className="mt-1 items-center rounded-2xl border-[1.5px] border-red-300 py-3"
            >
              <Text className="font-nunito-extrabold text-sm text-red-700">
                {enviando ? 'Borrando…' : 'Borrar mi cuenta'}
              </Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              onPress={() => router.replace('/apoderado')}
              disabled={enviando}
              className="items-center py-2"
            >
              <Text className="font-nunito-extrabold text-[13px] text-primario-claro underline">
                Volver sin borrar
              </Text>
            </Pressable>
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

export default function PantallaBorrarCuenta() {
  return (
    <Protegida rol="apoderado">
      <BorrarCuenta />
    </Protegida>
  );
}
