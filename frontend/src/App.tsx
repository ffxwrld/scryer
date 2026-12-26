import { TerminalShell } from './components/TerminalShell';
import { AuthProvider } from './contexts/AuthContext';

export function App() {
  return (
    <AuthProvider>
      <TerminalShell />
    </AuthProvider>
  );
}
