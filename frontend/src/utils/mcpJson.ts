import type { MCPServerSpec } from "../types";

export type ParsedMcpServerSpec = MCPServerSpec & { _hasExplicitDescription: boolean };

const MCP_PATH_PLACEHOLDER_RE =
  /^(\/path\/to\/[a-z0-9._-]+|<path-to-[a-z0-9._-]+>|<workspace>|<project-dir>)$/i;

export function stripJsonCommentsAndTrailingCommas(raw: string): string {
  // Pass 1: strip // line comments and /* ... */ block comments only outside string literals
  let withoutComments = "";
  let inString = false;
  let escaped = false;
  for (let i = 0; i < raw.length; i++) {
    const ch = raw[i];
    const next = i + 1 < raw.length ? raw[i + 1] : "";
    if (inString) {
      withoutComments += ch;
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === '"') {
        inString = false;
      }
      continue;
    }
    if (ch === '"') {
      inString = true;
      withoutComments += ch;
    } else if (ch === "/" && next === "/") {
      i += 2;
      while (i < raw.length && raw[i] !== "\n") {
        i++;
      }
      if (i < raw.length && raw[i] === "\n") {
        withoutComments += "\n";
      }
    } else if (ch === "/" && next === "*") {
      i += 2;
      while (i + 1 < raw.length && !(raw[i] === "*" && raw[i + 1] === "/")) {
        i++;
      }
      i += 1;
    } else {
      withoutComments += ch;
    }
  }

  // Pass 2: strip trailing commas before } or ] only outside string literals
  let cleaned = "";
  inString = false;
  escaped = false;
  for (let i = 0; i < withoutComments.length; i++) {
    const ch = withoutComments[i];
    if (inString) {
      cleaned += ch;
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === '"') {
        inString = false;
      }
      continue;
    }
    if (ch === '"') {
      inString = true;
      cleaned += ch;
    } else if (ch === ",") {
      let j = i + 1;
      while (j < withoutComments.length && /\s/.test(withoutComments[j])) {
        j++;
      }
      if (
        j < withoutComments.length &&
        (withoutComments[j] === "}" || withoutComments[j] === "]")
      ) {
        continue;
      }
      cleaned += ch;
    } else {
      cleaned += ch;
    }
  }
  return cleaned.trim();
}

export function parseJsonLenient(raw: string): unknown {
  const trimmed = raw.trim();
  if (!trimmed) {
    throw new Error('MCP JSON is empty. Expected {"mcpServers": { ... }}.');
  }
  try {
    return JSON.parse(trimmed);
  } catch {
    try {
      return JSON.parse(stripJsonCommentsAndTrailingCommas(trimmed));
    } catch (err: unknown) {
      const baseMsg = err instanceof Error ? err.message : "Invalid JSON syntax";
      const hasUnescapedWinPath =
        /[A-Za-z]:\\(?!\\)/.test(trimmed) ||
        /(?:^|[^\\])(?:\\\\)*\\(?![\\/"bfnrtu])/.test(trimmed);
      if (hasUnescapedWinPath) {
        throw new Error(
          `${baseMsg} — Hint: Windows paths in JSON require escaped backslashes (\\\\) or forward slashes (/).`
        );
      }
      throw new Error(baseMsg);
    }
  }
}

export function parseOptionalTimeoutMs(raw: unknown): number | undefined {
  if (raw === null || raw === undefined || typeof raw === "boolean") {
    return undefined;
  }
  let parsed: number;
  if (typeof raw === "number") {
    if (!Number.isFinite(raw) || !Number.isInteger(raw)) {
      return undefined;
    }
    parsed = raw;
  } else if (typeof raw === "string") {
    const cleaned = raw.trim();
    if (!cleaned || !/^[+-]?\d+$/.test(cleaned)) {
      return undefined;
    }
    parsed = Number.parseInt(cleaned, 10);
    if (!Number.isFinite(parsed) || !Number.isInteger(parsed)) {
      return undefined;
    }
  } else {
    return undefined;
  }
  return parsed >= 1 ? parsed : undefined;
}

export function toStandardMcpEntry(srv: MCPServerSpec): Record<string, unknown> {
  const timeout = parseOptionalTimeoutMs(srv.timeout);
  if (srv.transport === "sse" || srv.transport === "http") {
    return {
      type: srv.transport,
      url: srv.url || "",
      ...(srv.headers && Object.keys(srv.headers).length > 0 ? { headers: srv.headers } : {}),
      ...(srv.env && Object.keys(srv.env).length > 0 ? { env: srv.env } : {}),
      ...(timeout !== undefined ? { timeout } : {}),
    };
  }
  return {
    command: srv.command || "npx",
    args: srv.args || [],
    ...(srv.cwd && srv.cwd.trim() ? { cwd: srv.cwd.trim() } : {}),
    ...(srv.env && Object.keys(srv.env).length > 0 ? { env: srv.env } : {}),
    ...(timeout !== undefined ? { timeout } : {}),
  };
}

export function formatMcpServersJson(servers: MCPServerSpec[]): string {
  return JSON.stringify(
    {
      mcpServers: Object.fromEntries(servers.map((s) => [s.id, toStandardMcpEntry(s)])),
    },
    null,
    2
  );
}

export function parseMcpServersPayload(
  rawJson: string,
  opts: { autoReplacePathPlaceholder: boolean; fallbackServerId?: string }
): ParsedMcpServerSpec[] {
  const parsed = parseJsonLenient(rawJson);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error('Expected a JSON object such as {"mcpServers": { ... }}.');
  }
  const rootObj = parsed as Record<string, unknown>;

  let rawServersObj: Record<string, unknown>;
  if (
    rootObj.mcpServers &&
    typeof rootObj.mcpServers === "object" &&
    !Array.isArray(rootObj.mcpServers)
  ) {
    rawServersObj = rootObj.mcpServers as Record<string, unknown>;
  } else if (rootObj.mcp && typeof rootObj.mcp === "object" && !Array.isArray(rootObj.mcp)) {
    rawServersObj = rootObj.mcp as Record<string, unknown>;
  } else if (
    opts.fallbackServerId &&
    (typeof rootObj.command === "string" ||
      Array.isArray(rootObj.command) ||
      typeof rootObj.url === "string" ||
      typeof rootObj.serverUrl === "string")
  ) {
    rawServersObj = { [opts.fallbackServerId]: rootObj };
  } else {
    rawServersObj = rootObj;
  }

  const entries = Object.entries(rawServersObj).filter(
    ([, val]) => val && typeof val === "object" && !Array.isArray(val)
  ) as Array<[string, Record<string, unknown>]>;

  if (entries.length === 0) {
    throw new Error("No MCP server entries found inside the JSON object.");
  }

  const deduped = new Map<string, ParsedMcpServerSpec>();
  for (const [rawId, cfg] of entries) {
    const id = rawId.trim().replace(/\s+/g, "-");
    if (!id) continue;

    const urlVal =
      typeof cfg.url === "string"
        ? cfg.url.trim()
        : typeof cfg.serverUrl === "string"
          ? cfg.serverUrl.trim()
          : undefined;
    const rawType =
      typeof cfg.type === "string"
        ? cfg.type.toLowerCase().trim()
        : typeof cfg.transport === "string"
          ? cfg.transport.toLowerCase().trim()
          : "";
    const transport: "stdio" | "sse" | "http" =
      rawType === "sse"
        ? "sse"
        : rawType === "http"
          ? "http"
          : rawType === "stdio" || rawType === "local"
            ? "stdio"
            : urlVal || rawType === "remote"
              ? "sse"
              : "stdio";

    let command: string | undefined = typeof cfg.command === "string" ? cfg.command : undefined;
    let args: string[] = Array.isArray(cfg.args) ? cfg.args.map((a) => String(a)) : [];
    if (Array.isArray(cfg.command) && cfg.command.length > 0) {
      command = String(cfg.command[0]);
      args = cfg.command.slice(1).map((a) => String(a));
    }
    if (opts.autoReplacePathPlaceholder) {
      args = args.map((a) => (MCP_PATH_PLACEHOLDER_RE.test(a.trim()) ? "${WORKSPACE}" : a));
    }

    let cwd: string | undefined =
      typeof cfg.cwd === "string" && cfg.cwd.trim() ? cfg.cwd.trim() : undefined;
    if (cwd && opts.autoReplacePathPlaceholder && MCP_PATH_PLACEHOLDER_RE.test(cwd)) {
      cwd = "${WORKSPACE}";
    }

    const rawEnv =
      (cfg.env && typeof cfg.env === "object" && !Array.isArray(cfg.env) ? cfg.env : null) ||
      (cfg.environment &&
      typeof cfg.environment === "object" &&
      !Array.isArray(cfg.environment)
        ? cfg.environment
        : null);
    const env: Record<string, string> = {};
    if (rawEnv) {
      Object.entries(rawEnv as Record<string, unknown>).forEach(([k, v]) => {
        if (k.trim()) env[k.trim()] = String(v ?? "");
      });
    }

    const rawHeaders =
      cfg.headers && typeof cfg.headers === "object" && !Array.isArray(cfg.headers)
        ? cfg.headers
        : null;
    const headers: Record<string, string> = {};
    if (rawHeaders) {
      Object.entries(rawHeaders as Record<string, unknown>).forEach(([k, v]) => {
        if (k.trim()) headers[k.trim()] = String(v ?? "");
      });
    }

    const hasExplicitDescription =
      typeof cfg.description === "string" && cfg.description.trim().length > 0;
    const description = hasExplicitDescription
      ? (cfg.description as string).trim()
      : transport === "stdio"
        ? `Stdio MCP server (${command || "npx"} ${args.slice(0, 2).join(" ")})`.trim()
        : `Remote MCP server (${urlVal || transport})`;
    const timeout = parseOptionalTimeoutMs(cfg.timeout);

    deduped.set(id, {
      id,
      description,
      transport,
      command: transport === "stdio" ? command || "npx" : undefined,
      args: transport === "stdio" ? args : [],
      cwd: transport === "stdio" ? cwd : undefined,
      url: transport !== "stdio" ? urlVal || "" : undefined,
      headers: transport !== "stdio" ? headers : {},
      env,
      ...(timeout !== undefined ? { timeout } : {}),
      _hasExplicitDescription: hasExplicitDescription,
    });
  }

  const results = Array.from(deduped.values());
  if (results.length === 0) {
    throw new Error("Could not parse any valid MCP server IDs.");
  }
  return results;
}
