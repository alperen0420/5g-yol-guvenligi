import { registerRootComponent } from 'expo';

import App from './App';

// registerRootComponent calls AppRegistry.registerComponent('main', () => App);
// It also ensures that the application uses the same registered entry point in every build,
// the environment is set up appropriately
registerRootComponent(App);
