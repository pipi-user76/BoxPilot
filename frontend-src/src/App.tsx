import React from 'react';
import { BrowserRouter, Navigate, Route, Routes, useSearchParams } from 'react-router-dom';
import { AuthProvider } from './contexts/AuthContext';
import { ErrorBoundary } from './components/ErrorBoundary';
import { ProtectedRoute } from './components/ProtectedRoute';
import { AppShell } from './components/AppShell';
import { LoginPage } from './pages/LoginPage';
import { KbPage } from './pages/KbPage';
import { SchedulesPage } from './pages/SchedulesPage';
import { UsersPage } from './pages/UsersPage';
import { WorkHomePage } from './pages/WorkHomePage';
import { WorkspacePage } from './pages/WorkspacePage';

const WorkspaceRedirect: React.FC = () => {
  const [searchParams] = useSearchParams();
  const view = searchParams.get('view') || '';
  if (view.startsWith('/ui/') && !view.startsWith('//')) {
    const inner = view.slice('/ui'.length);
    if (inner && inner !== '/workspace.html') {
      return <Navigate to={inner} replace />;
    }
  }
  return <Navigate to="/work" replace />;
};

export const AppRoutes: React.FC = () => (
  <Routes>
    <Route path="/login" element={<LoginPage />} />
    <Route path="/login.html" element={<LoginPage />} />

    <Route
      element={
        <ProtectedRoute>
          <AppShell />
        </ProtectedRoute>
      }
    >
      <Route path="/" element={<WorkHomePage />} />
      <Route path="/work" element={<WorkHomePage />} />
      <Route path="/workspace.html" element={<WorkspaceRedirect />} />

      <Route path="/task_list.html" element={<Navigate to="/work" replace />} />
      <Route path="/tasks" element={<Navigate to="/work" replace />} />
      <Route path="/create_task.html" element={<Navigate to="/work" replace />} />
      <Route path="/create" element={<Navigate to="/work" replace />} />

      <Route path="/kb.html" element={<KbPage />} />
      <Route path="/kb" element={<KbPage />} />

      <Route path="/agent.html" element={<WorkspacePage />} />
      <Route path="/agent" element={<WorkspacePage />} />

      <Route path="/schedules.html" element={<SchedulesPage />} />
      <Route path="/schedules" element={<SchedulesPage />} />

      <Route
        path="/users.html"
        element={
          <ProtectedRoute requireAdmin>
            <UsersPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/users"
        element={
          <ProtectedRoute requireAdmin>
            <UsersPage />
          </ProtectedRoute>
        }
      />
    </Route>

    <Route path="*" element={<Navigate to="/work" replace />} />
  </Routes>
);

export const App: React.FC = () => (
  <ErrorBoundary>
    <BrowserRouter basename="/ui">
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  </ErrorBoundary>
);

export default App;
