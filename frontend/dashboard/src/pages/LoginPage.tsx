import { useState, type FormEvent } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { LogIn, ShieldCheck, UserPlus } from 'lucide-react';
import { useAuth } from '../auth/AuthContext';
import { Button, Card, CardBody, Input } from '../components/ui';

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function LoginPage() {
  const { isAuthenticated, loading, login, register } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [emailError, setEmailError] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);

  if (isAuthenticated) {
    return <Navigate to="/" replace />;
  }

  const fromPath =
    (location.state as { from?: { pathname?: string } } | null)?.from?.pathname || '/';

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setEmailError(null);
    setPasswordError(null);
    setSubmitError(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail) {
      setEmailError('Email address is required.');
      return;
    }
    if (!EMAIL_RE.test(trimmedEmail)) {
      setEmailError('Enter a valid email address.');
      return;
    }
    if (!password) {
      setPasswordError('Password is required.');
      return;
    }
    if (mode === 'register' && password.length < 8) {
      setPasswordError('Password must be at least 8 characters.');
      return;
    }

    try {
      if (mode === 'register') {
        await register(trimmedEmail, password, fullName);
      } else {
        await login(trimmedEmail, password);
      }
      navigate(fromPath, { replace: true });
    } catch (err) {
      setSubmitError(
        err instanceof Error ? err.message : 'Unable to authenticate with the backend.',
      );
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-12">
      <div className="w-full max-w-md">
        <div className="mb-6 flex flex-col items-center text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-blue-600 text-white shadow-xs">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <h1 className="mt-4 text-2xl font-semibold tracking-tight text-slate-900">
            {mode === 'login' ? 'Sign in to WebTester AI' : 'Create WebTester AI Account'}
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            {mode === 'login'
              ? 'Sign in with your workspace email and password.'
              : 'Register a new account to manage your testing projects.'}
          </p>
        </div>

        <Card>
          <CardBody className="p-6">
            <div className="mb-5 grid grid-cols-2 rounded-lg bg-slate-100 p-1 text-xs font-medium">
              <button
                type="button"
                onClick={() => {
                  setMode('login');
                  setSubmitError(null);
                  setPasswordError(null);
                }}
                className={`rounded-md py-1.5 transition-colors ${
                  mode === 'login'
                    ? 'bg-white text-slate-900 shadow-xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                Sign In
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode('register');
                  setSubmitError(null);
                  setPasswordError(null);
                }}
                className={`rounded-md py-1.5 transition-colors ${
                  mode === 'register'
                    ? 'bg-white text-slate-900 shadow-xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                Create Account
              </button>
            </div>

            <form onSubmit={(e) => void handleSubmit(e)} noValidate className="space-y-4">
              {submitError && (
                <div
                  role="alert"
                  className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-700"
                >
                  {submitError}
                </div>
              )}

              {mode === 'register' && (
                <Input
                  label="Full Name (Optional)"
                  type="text"
                  name="fullName"
                  autoComplete="name"
                  placeholder="Jane Doe"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  disabled={loading}
                />
              )}

              <Input
                label="Workspace Email"
                type="email"
                name="email"
                autoComplete="email"
                placeholder="you@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                error={emailError ?? undefined}
                disabled={loading}
              />

              <Input
                label="Password"
                type="password"
                name="password"
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                error={passwordError ?? undefined}
                disabled={loading}
              />

              <Button
                type="submit"
                variant="primary"
                size="lg"
                loading={loading}
                icon={
                  mode === 'login' ? (
                    <LogIn className="h-4 w-4" />
                  ) : (
                    <UserPlus className="h-4 w-4" />
                  )
                }
                className="w-full"
              >
                {loading
                  ? 'Verifying session...'
                  : mode === 'login'
                    ? 'Sign In'
                    : 'Create Account'}
              </Button>
            </form>

            <p className="mt-4 text-center text-xs text-slate-500">
              Authenticated via an <code className="rounded bg-slate-100 px-1 py-0.5">HttpOnly</code>{' '}
              session cookie (<code className="rounded bg-slate-100 px-1 py-0.5">wt_session</code>).
            </p>
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
