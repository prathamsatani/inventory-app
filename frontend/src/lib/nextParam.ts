/** Only allow same-site redirect targets: resolve against a placeholder origin and keep the path. */
export const safeNext = (n: string | null) => {
  try {
    const u = new URL(n ?? "/", "http://x");
    return u.origin === "http://x" ? u.pathname + u.search + u.hash : "/";
  } catch {
    return "/";
  }
};
