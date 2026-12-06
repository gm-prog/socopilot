import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";

export default function LoginPage() {
  const { login, isAuthenticated, status } = useAuth();
  const navigate = useNavigate();
  const [tenantName, setTenantName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (status !== "loading" && isAuthenticated) {
      navigate("/alerts", { replace: true });
    }
  }, [isAuthenticated, navigate, status]);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setLoading(true);
    setError(null);

    try {
      await login(tenantName, email.trim(), password);
      navigate("/alerts", { replace: true });
    } catch {
      setError("Unable to sign in. Check your credentials and try again.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-[#080604]">
      <form onSubmit={handleSubmit} className="p-6 bg-[#0b0b0b] rounded shadow-md w-full max-w-sm border border-zinc-900">
        <h2 className="text-white text-lg mb-4">Sign in</h2>
        {error && <div className="text-rose-400 text-sm mb-2">{error}</div>}

        <label htmlFor="tenant-name" className="block mb-2 text-slate-400">Workspace name</label>
        <p id="tenant-help" className="text-slate-400 text-sm mb-2">Exact workspace name supplied by your administrator</p>
        <input id="tenant-name" aria-describedby="tenant-help" className="w-full mb-3 p-2 bg-[#111] text-white border border-zinc-900" value={tenantName} onChange={(e) => setTenantName(e.target.value)} minLength={2} maxLength={255} required />

        <label htmlFor="email" className="block mb-2 text-slate-400">Email</label>
        <input
          id="email"
          type="email"
          className="w-full mb-3 p-2 bg-[#111] text-white border border-zinc-900 focus:outline-none focus:border-phosphor-teal"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
        />

        <label htmlFor="password" className="block mb-2 text-slate-400">Password</label>
        <input
          id="password"
          type="password"
          className="w-full mb-3 p-2 bg-[#111] text-white border border-zinc-900 focus:outline-none focus:border-phosphor-teal"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />

        <button
          disabled={loading || status === "loading"}
          className="w-full p-2 bg-phosphor-teal text-black font-bold uppercase tracking-wider text-sm transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          {loading ? "Signing in..." : "Sign In"}
        </button>
      </form>
    </div>
  );
}
