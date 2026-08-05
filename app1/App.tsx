import { StatusBar } from 'expo-status-bar';

import { AppScreen } from './src/screens/AppScreen';

export default function App() {
  return (
    <>
      <StatusBar style="dark" animated />
      <AppScreen />
    </>
  );
}
