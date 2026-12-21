/** Only allow same-site redirect targets: resolve against a placeholder origin and keep the path. */
export const safeNext = (n: string | null) => {
  try {
    const u = new URL(n ?? "/", "http://x");
    const p = u.pathname + u.search + u.hash;
    // A path that starts with // (after dot segments are removed) names another host.
    return u.origin === "http://x" && !p.startsWith("//") ? p : "/";
  } catch {
    return "/";
  }
};
