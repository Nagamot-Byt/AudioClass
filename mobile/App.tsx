import React, { useEffect, useState } from "react";
import {
  Button,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import {
  AudioModule,
  RecordingPresets,
  setAudioModeAsync,
  useAudioRecorder,
  useAudioRecorderState,
} from "expo-audio";
import * as SecureStore from "expo-secure-store";
import { StatusBar } from "expo-status-bar";

const SERVER_URL_KEY = "audioclass.serverUrl";
const API_KEY_KEY = "audioclass.apiKey";

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export default function App() {
  const [serverUrl, setServerUrl] = useState("https://TU-TUNEL.ngrok-free.app");
  const [apiKey, setApiKey] = useState("");
  const [language, setLanguage] = useState("es");
  const [status, setStatus] = useState("Configura el servidor y pulsa Guardar.");
  const [transcript, setTranscript] = useState("");

  const recorder = useAudioRecorder({
    ...RecordingPresets.HIGH_QUALITY,
    directory: "document",
  });
  const recorderState = useAudioRecorderState(recorder);

  useEffect(() => {
    const load = async () => {
      try {
        const savedUrl = await SecureStore.getItemAsync(SERVER_URL_KEY);
        const savedKey = await SecureStore.getItemAsync(API_KEY_KEY);
        if (savedUrl) setServerUrl(savedUrl);
        if (savedKey) setApiKey(savedKey);
      } catch (error) {
        setStatus(`No se pudo cargar la configuración: ${errorMessage(error)}`);
      }
    };
    void load();

    const askPermission = async () => {
      try {
        const permission = await AudioModule.requestRecordingPermissionsAsync();
        if (!permission.granted) {
          setStatus("Permiso de micrófono denegado. Actívalo en Ajustes.");
          return;
        }
        await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true });
        setStatus("Listo para grabar.");
      } catch (error) {
        setStatus(`Error de audio: ${errorMessage(error)}`);
      }
    };
    void askPermission();
  }, []);

  const saveSettings = async () => {
    try {
      await SecureStore.setItemAsync(SERVER_URL_KEY, serverUrl.trim());
      await SecureStore.setItemAsync(API_KEY_KEY, apiKey.trim());
      setStatus("Conexión guardada en el almacén seguro.");
    } catch (error) {
      setStatus(`No se pudo guardar: ${errorMessage(error)}`);
    }
  };

  const startRecording = async () => {
    try {
      await recorder.prepareToRecordAsync({
        ...RecordingPresets.HIGH_QUALITY,
        directory: "document",
      });
      recorder.record();
      setStatus("Grabando...");
    } catch (error) {
      setStatus(`No se pudo iniciar: ${errorMessage(error)}`);
    }
  };

  const stopRecording = async () => {
    try {
      await recorder.stop();
      setStatus("Grabación lista. Pulsa Transcribir.");
    } catch (error) {
      setStatus(`No se pudo detener: ${errorMessage(error)}`);
    }
  };

  const transcribe = async () => {
    if (!recorder.uri) {
      setStatus("Primero graba una clase.");
      return;
    }
    if (!serverUrl.trim() || serverUrl.includes("TU-TUNEL")) {
      setStatus("Configura la URL HTTPS del servidor.");
      return;
    }
    setStatus("Enviando audio...");
    try {
      const form = new FormData();
      form.append("file", {
        uri: recorder.uri,
        name: `clase-${Date.now()}.m4a`,
        type: "audio/m4a",
      } as any);
      form.append("language", language || "auto");
      const response = await fetch(`${serverUrl.trim().replace(/\/+$/, "")}/transcribe`, {
        method: "POST",
        headers: {
          "X-API-Key": apiKey.trim(),
          Accept: "application/json",
        },
        body: form,
      });
      const payload = await response.json();
      if (!response.ok) {
        throw new Error(payload.detail || `HTTP ${response.status}`);
      }
      setTranscript(String(payload.text ?? JSON.stringify(payload)));
      setStatus("Transcripción recibida.");
    } catch (error) {
      setStatus(`Error: ${errorMessage(error)}`);
    }
  };

  return (
    <View style={styles.container}>
      <StatusBar style="light" />
      <ScrollView contentContainerStyle={styles.content}>
        <Text style={styles.title}>AudioClass</Text>
        <Text style={styles.status}>{status}</Text>

        <Text style={styles.label}>URL HTTPS del servidor</Text>
        <TextInput
          style={styles.input}
          value={serverUrl}
          onChangeText={setServerUrl}
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType="url"
        />

        <Text style={styles.label}>Clave API</Text>
        <TextInput
          style={styles.input}
          value={apiKey}
          onChangeText={setApiKey}
          autoCapitalize="none"
          autoCorrect={false}
          secureTextEntry
        />

        <Text style={styles.label}>Idioma (es, en, pt o auto)</Text>
        <TextInput
          style={styles.input}
          value={language}
          onChangeText={setLanguage}
          autoCapitalize="none"
          autoCorrect={false}
        />

        <View style={styles.row}>
          <Button title="Guardar" onPress={() => void saveSettings()} />
          <Button
            title={recorderState.isRecording ? "Detener" : "Grabar"}
            onPress={() => void (recorderState.isRecording ? stopRecording() : startRecording())}
          />
        </View>
        <Button title="Transcribir" onPress={() => void transcribe()} />

        <Text style={styles.label}>Transcripción</Text>
        <Text style={styles.transcript}>{transcript || "Aquí aparecerá el texto."}</Text>
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: "#0f172a",
  },
  content: {
    padding: 20,
    gap: 12,
  },
  title: {
    color: "#60a5fa",
    fontSize: 28,
    fontWeight: "bold",
  },
  status: {
    color: "#e2e8f0",
    fontSize: 14,
  },
  label: {
    color: "#94a3b8",
    fontSize: 13,
    marginTop: 8,
  },
  input: {
    backgroundColor: "#1e293b",
    borderColor: "#334155",
    borderWidth: 1,
    borderRadius: 8,
    color: "#f8fafc",
    padding: 12,
  },
  row: {
    flexDirection: "row",
    gap: 12,
  },
  transcript: {
    backgroundColor: "#1e293b",
    borderRadius: 8,
    color: "#f8fafc",
    lineHeight: 20,
    minHeight: 120,
    padding: 12,
  },
});
