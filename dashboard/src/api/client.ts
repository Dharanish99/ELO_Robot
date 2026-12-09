import {
  AudioStatusResponse,
  LaptopAudioStatusResponse,
  CameraStatus,
  CommandResponse,
  EloStatusResponse,
  EloTarget,
  HealthResponse,
  PrivacyResponse,
  RestrictionsResponse,
  RobotMode,
  RobotStateResponse,
  SessionCurrentResponse,
  SessionReportDetail,
  SessionReportSummary,
  TrackingState,
} from '../types';
import { dedupeTargetsById } from '../targetDeduplication';

const REQUEST_TIMEOUT_MS = 3500;

// Configurable Raspberry Pi Core URL via Expo environment variable
// Set EXPO_PUBLIC_ELO_CORE_URL in .env (e.g., http://192.168.1.100:8090)
export const DEFAULT_ELO_CORE_URL =
  process.env.EXPO_PUBLIC_ELO_CORE_URL || 'http://192.168.1.100:8090';

// Laptop Mode talks directly to the laptop that hosts the AI backend. This is
// intentionally distinct from the Pi Core URL: a phone cannot access its
// laptop's microphone or speakers, but the backend process can.
export const DEFAULT_ELO_BACKEND_URL = process.env.EXPO_PUBLIC_ELO_BACKEND_URL || '';

export class ApiError extends Error {
  statusCode?: number;
  constructor(message: string, statusCode?: number) {
    super(message);
    this.name = 'ApiError';
    this.statusCode = statusCode;
  }
}

function errorMessageFromPayload(payload: any, fallback: string): string {
  const candidates = [
    payload?.error?.message,
    payload?.detail?.message,
    payload?.message,
    payload?.detail,
    payload?.reason,
    payload?.error,
  ];
  const message = candidates.find((value) => typeof value === 'string' && value.trim().length > 0);
  return typeof message === 'string' ? message.trim() : fallback;
}

async function apiErrorFromResponse(response: Response, fallback: string): Promise<ApiError> {
  const payload = await response.json().catch(() => ({}));
  return new ApiError(errorMessageFromPayload(payload, fallback), response.status);
}

/**
 * Normalizes user-inputted base URL to ensure proper protocol and no trailing slash.
 */
export function normalizeBaseUrl(url: string): string {
  let cleaned = (url || '').trim();
  if (!cleaned) {
    return DEFAULT_ELO_CORE_URL;
  }
  if (!cleaned.startsWith('http://') && !cleaned.startsWith('https://')) {
    cleaned = `http://${cleaned}`;
  }
  return cleaned.replace(/\/+$/, '');
}

export function normalizeBackendUrl(url: string): string {
  const cleaned = (url || '').trim();
  if (!cleaned) return '';
  return normalizeBaseUrl(cleaned);
}

function laptopBackendRoot(url: string): string {
  const root = normalizeBackendUrl(url);
  if (!root) {
    throw new ApiError('Laptop Mode is not configured. Set EXPO_PUBLIC_ELO_BACKEND_URL to the laptop backend address.');
  }
  return root;
}

/**
 * Normalizes case/naming differences in robot modes.
 */
export function normalizeRobotMode(rawMode?: string): RobotMode {
  if (!rawMode) return 'stopped';
  const lower = String(rawMode).toLowerCase();
  if (lower === 'follow' || lower === 'following' || lower === 'moving') return 'moving';
  if (lower === 'interact' || lower === 'interacting') return 'interacting';
  if (lower === 'stop' || lower === 'stopped') return 'stopped';
  return 'unknown';
}

/**
 * Normalizes status payloads from Raspberry Pi ELO Core GET /status.
 */
export function normalizeStatusResponse(data: any): EloStatusResponse {
  const rawState = data?.state ?? data?.mode ?? data?.robot_state ?? data?.current_mode;
  const rawTargetId =
    data?.target_id ??
    data?.selected_id ??
    (typeof data?.target === 'string' || typeof data?.target === 'number'
      ? data.target
      : data?.target?.id);
  const normalizedTargetId = rawTargetId != null ? String(rawTargetId) : null;
  const rawSafetyStatus = String(data?.safety_status ?? '').toLowerCase();
  const safetyStatus: 'clear' | 'blocked' | 'unknown' = rawSafetyStatus === 'clear' || rawSafetyStatus === 'blocked'
    ? rawSafetyStatus
    : 'unknown';
  const rawObstacle = data?.obstacle ?? data?.obstacle_detected;
  const obstacle = typeof rawObstacle === 'boolean'
    ? rawObstacle
    : safetyStatus === 'blocked'
    ? true
    : safetyStatus === 'clear'
    ? false
    : data?.avoid_active === true
    ? true
    : null;
  const rawAudioStatus = data?.audio_status ?? data?.audio?.status;
  const rawAiConnected = data?.ai_connected ?? data?.backend_connected ??
    (data?.ai_status === 'connected' || data?.ai_status === true ? true : undefined);
  const rawAudioReady = data?.audio_ready ?? data?.audio?.ready;
  const rawDisplayConnected = data?.display_connected ?? data?.display?.connected;
  const rawMicrophoneMuted =
    data?.microphone_muted ??
    data?.audio_muted ??
    data?.audio?.muted ??
    data?.settings?.microphoneMuted;
  const rawDemoMode = data?.uncalibratedDemo ?? data?.motion?.uncalibrated_demo;
  const demoMode = rawDemoMode && typeof rawDemoMode === 'object' && typeof rawDemoMode.enabled === 'boolean'
    ? {
        enabled: rawDemoMode.enabled,
        active: typeof rawDemoMode.active === 'boolean' ? rawDemoMode.active : undefined,
        armedTargetId: rawDemoMode.armedTargetId != null ? String(rawDemoMode.armedTargetId) : null,
        latchedReason: typeof rawDemoMode.latchedReason === 'string' ? rawDemoMode.latchedReason : null,
        maxMotorPercent: typeof rawDemoMode.maxMotorPercent === 'number' ? rawDemoMode.maxMotorPercent : undefined,
        obstacleMarginCm: typeof rawDemoMode.obstacleMarginCm === 'number' ? rawDemoMode.obstacleMarginCm : undefined,
        maxContinuousDriveSeconds: typeof rawDemoMode.maxContinuousDriveSeconds === 'number'
          ? rawDemoMode.maxContinuousDriveSeconds
          : undefined,
      }
    : null;

  return {
    online: data?.online !== undefined ? !!data.online : true,
    state: normalizeRobotMode(rawState),
    mode: data?.mode,
    target_id: normalizedTargetId,
    stop_confirmed: typeof data?.stop_confirmed === 'boolean' ? data.stop_confirmed : null,
    obstacle,
    safety_status: obstacle === true ? 'blocked' : obstacle === false ? 'clear' : 'unknown',
    safety_locked: typeof data?.safety_locked === 'boolean'
      ? data.safety_locked
      : obstacle === true
      ? true
      : obstacle === false
      ? false
      : null,
    obstacle_detail: data?.obstacle_detail || undefined,
    ai_connected: typeof rawAiConnected === 'boolean' ? rawAiConnected : null,
    audio_ready: typeof rawAudioReady === 'boolean' ? rawAudioReady : null,
    audio_status: rawAudioStatus,
    display_connected: typeof rawDisplayConnected === 'boolean' ? rawDisplayConnected : null,
    microphone_muted: typeof rawMicrophoneMuted === 'boolean' ? rawMicrophoneMuted : undefined,
    demo_mode: demoMode,
    last_updated: data?.last_updated || data?.server_time || data?.timestamp || new Date().toISOString(),
    last_error: data?.last_error ?? null,
  };
}

/**
 * Normalizes a single tracking state string from the Pi.
 */
function normalizeTrackingState(raw?: string): TrackingState {
  if (!raw) return 'tracked';
  const lower = raw.toLowerCase();
  if (lower === 'reacquiring' || lower === 're_acquiring') return 'reacquiring';
  if (lower === 'lost') return 'lost';
  return 'tracked';
}

/**
 * Normalizes targets from Raspberry Pi ELO Core GET /targets.
 * Preserves bbox and tracking_state when present.
 */
export function normalizeTargets(data: any): EloTarget[] {
  const rawList = Array.isArray(data)
    ? data
    : Array.isArray(data?.targets)
    ? data.targets
    : [];

  const normalized = rawList.map((t: any, index: number) => {
    const id = String(t.id ?? t.target_id ?? index + 1);
    const label = t.label ?? t.name ?? `Person ${index + 1}`;

    const target: EloTarget = {
      id,
      label,
      confidence: typeof t.confidence === 'number'
        ? t.confidence
        : typeof t.score === 'number'
        ? t.score
        : undefined,
      distance: typeof t.distance === 'number' ? t.distance : undefined,
      frame_timestamp: typeof t.frame_timestamp === 'number'
        ? t.frame_timestamp
        : typeof t.timestamp === 'number'
        ? t.timestamp
        : typeof data?.frame_timestamp === 'number'
        ? data.frame_timestamp
        : undefined,
      tracking_state: normalizeTrackingState(t.tracking_state),
    };

    // Preserve normalized bbox if present and valid
    if (t.bbox && typeof t.bbox === 'object') {
      const { x, y, width, height } = t.bbox;
      if (
        typeof x === 'number' &&
        typeof y === 'number' &&
        typeof width === 'number' &&
        typeof height === 'number'
      ) {
        target.bbox = { x, y, width, height };
      }
    }

    return target;
  });

  return dedupeTargetsById(normalized);
}

async function requestWithTimeout(
  url: string,
  options: RequestInit = {},
  timeoutMs: number = REQUEST_TIMEOUT_MS
): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const res = await fetch(url, {
      ...options,
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
        ...(options.headers || {}),
      },
    });
    return res;
  } catch (error: any) {
    if (error?.name === 'AbortError') {
      throw new ApiError('Connection timed out. Check the selected ELO route and network.', 408);
    }
    throw new ApiError(error?.message || 'Network request failed');
  } finally {
    clearTimeout(timer);
  }
}

export const api = {
  /**
   * Health check for Raspberry Pi ELO Core (GET /health)
   */
  async checkHealth(baseUrl: string): Promise<HealthResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/health`, { method: 'GET' }, 2500);
    if (!res.ok) {
      throw new ApiError(`Health check failed with status ${res.status}`, res.status);
    }
    const data = await res.json().catch(() => ({ status: 'ok' }));
    return data;
  },

  /**
   * Fetch current robot operating mode (maps to Pi Core /status)
   */
  async getRobotState(baseUrl: string): Promise<RobotStateResponse> {
    const status = await this.getEloStatus(baseUrl);
    return {
      mode: status.state,
      updatedAt: status.last_updated,
    };
  },

  /**
   * Command robot mode switch (maps to Pi Core POST /mode)
   */
  async setRobotMode(baseUrl: string, mode: RobotMode): Promise<RobotStateResponse> {
    const piMode = mode === 'moving' ? 'FOLLOW' : mode === 'interacting' ? 'INTERACT' : 'STOP';
    const res = await this.setEloMode(baseUrl, piMode);
    return {
      mode: res.state || mode,
      updatedAt: new Date().toISOString(),
    };
  },

  /**
   * Active session time info (returns null if 404 or inactive)
   */
  async getCurrentSession(baseUrl: string): Promise<SessionCurrentResponse | null> {
    const root = normalizeBaseUrl(baseUrl);
    try {
      const res = await requestWithTimeout(`${root}/api/session/current`, { method: 'GET' }, 2000);
      if (res.status === 404) {
        return null;
      }
      if (!res.ok) {
        throw new ApiError(`Failed to fetch current session (${res.status})`, res.status);
      }
      return res.json();
    } catch {
      return null;
    }
  },

  /**
   * Recent session reports summary list
   */
  async getSessionReports(baseUrl: string, limit: number = 10): Promise<SessionReportSummary[]> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/api/reports?limit=${limit}`, { method: 'GET' });
    if (!res.ok) {
      throw new ApiError(`Failed to fetch reports (${res.status})`, res.status);
    }
    return res.json();
  },

  /**
   * Full session report detail including transcript
   */
  async getSessionReportDetail(baseUrl: string, reportId: string): Promise<SessionReportDetail> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/api/reports/${encodeURIComponent(reportId)}`, {
      method: 'GET',
    });
    if (!res.ok) {
      throw new ApiError(`Failed to fetch report detail (${res.status})`, res.status);
    }
    return res.json();
  },

  /**
   * Daily interaction time restrictions
   */
  async getRestrictions(baseUrl: string): Promise<RestrictionsResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/api/restrictions`, { method: 'GET' });
    if (!res.ok) {
      throw new ApiError(`Failed to fetch restrictions (${res.status})`, res.status);
    }
    return res.json();
  },

  /**
   * Set daily interaction limit in minutes
   */
  async setRestrictions(baseUrl: string, dailyLimitMinutes: number): Promise<RestrictionsResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/api/restrictions`, {
      method: 'POST',
      body: JSON.stringify({ dailyLimitMinutes }),
    });
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Failed to save restrictions (${res.status})`);
    }
    return res.json();
  },

  /**
   * Exclude current session from report
   */
  async setPrivacyVisibility(baseUrl: string, enabled: boolean): Promise<PrivacyResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/api/privacy/visibility`, {
      method: 'POST',
      body: JSON.stringify({ enabled }),
    });
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Failed to update report privacy (${res.status})`);
    }
    return res.json();
  },

  /**
   * Mute robot microphone
   */
  async setPrivacyMute(baseUrl: string, enabled: boolean): Promise<PrivacyResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/api/privacy/mute`, {
      method: 'POST',
      body: JSON.stringify({ enabled }),
    });
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Failed to update microphone mute (${res.status})`);
    }
    return res.json();
  },

  // ─── Raspberry Pi ELO Core Endpoints (Port 8090) ───

  /**
   * Full ELO status from Pi Core: online, state, target, obstacle, AI, audio (GET /status)
   */
  async getEloStatus(baseUrl: string): Promise<EloStatusResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/status`, { method: 'GET' }, 2500);
    if (!res.ok) {
      throw new ApiError(`Failed to fetch ELO status (${res.status})`, res.status);
    }
    const data = await res.json();
    return normalizeStatusResponse(data);
  },

  /** Read the Pi V2 motion authority gate; missing/invalid data stays unknown. */
  async getMotionEnabled(baseUrl: string): Promise<boolean | null> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/v2/state`, { method: 'GET' }, 2500);
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Failed to fetch Pi motion gate (${res.status})`);
    }
    const data = await res.json();
    return typeof data?.motion?.enabled === 'boolean' ? data.motion.enabled : null;
  },

  /** Toggle the explicit bounded demo controller already running on the Pi. */
  async setDemoMode(baseUrl: string, enabled: boolean): Promise<{ success: boolean; enabled: boolean; message?: string }> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/v2/demo-mode`, {
      method: 'POST',
      body: JSON.stringify({ enabled }),
    });
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Demo Motion command failed (${res.status})`);
    }
    const data = await res.json().catch(() => ({}));
    return { success: data.success !== false, enabled: data.enabled === true, message: data.message };
  },

  /**
   * List of detected/trackable targets from Pi vision system (GET /targets)
   * Returns full EloTargetsResponse including bbox geometry.
   */
  async getTargetsRaw(baseUrl: string): Promise<{
    targets: EloTarget[];
    frame_timestamp?: number;
    frame_width?: number;
    frame_height?: number;
  }> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/targets`, { method: 'GET' }, 2500);
    if (!res.ok) {
      throw new ApiError(`Failed to fetch targets (${res.status})`, res.status);
    }
    const data = await res.json();
    return {
      targets: normalizeTargets(data),
      frame_timestamp: data?.frame_timestamp,
      frame_width: data?.frame_width,
      frame_height: data?.frame_height,
    };
  },

  /**
   * Legacy targets fetch — returns normalized target list only.
   */
  async getTargets(baseUrl: string): Promise<EloTarget[]> {
    const { targets } = await this.getTargetsRaw(baseUrl);
    return targets;
  },

  /**
   * Resolve a normalized point against the Pi's recent detection history.
   * V2 deliberately rejects ID-only selection via the legacy POST /target route.
   */
  async selectTargetAt(
    baseUrl: string,
    point: { x: number; y: number; frame_timestamp: number; tolerance?: number }
  ): Promise<CommandResponse> {
    const { x, y, frame_timestamp } = point;
    const tolerance = point.tolerance ?? 0.04;
    if (
      !Number.isFinite(x) || !Number.isFinite(y) ||
      x < 0 || x > 1 || y < 0 || y > 1 ||
      !Number.isFinite(frame_timestamp) ||
      !Number.isFinite(tolerance) || tolerance <= 0 || tolerance > 0.5
    ) {
      throw new ApiError('Invalid target point or frame timestamp', 400);
    }

    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/v2/target/select`, {
      method: 'POST',
      body: JSON.stringify({ x, y, frame_timestamp, tolerance }),
    });
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Target selection failed (${res.status})`);
    }
    const data = await res.json().catch(() => ({ success: false }));
    return {
      ...data,
      success: data.success === true,
      target_id: data.target_id != null ? String(data.target_id) : null,
      error: data.reason || data.error,
    };
  },

  /** Cancel the current Pi target. The Pi also cancels tracker reacquisition. */
  async clearTarget(baseUrl: string): Promise<CommandResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/v2/target/clear`, {
      method: 'POST',
      body: JSON.stringify({}),
    });
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Target clear failed (${res.status})`);
    }
    const data = await res.json().catch(() => ({ success: true }));
    return {
      ...data,
      success: data.success !== false,
      target_id: null,
      error: data.message || data.reason || data.error,
    };
  },

  /**
   * Request mode change: FOLLOW, INTERACT, or STOP (POST /mode)
   * Pi validates command and returns confirmed state.
   */
  async setEloMode(baseUrl: string, mode: 'FOLLOW' | 'INTERACT' | 'STOP'): Promise<CommandResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/mode`, {
      method: 'POST',
      body: JSON.stringify({ mode }),
    });
    if (!res.ok) {
      const error = await apiErrorFromResponse(res, `Mode command failed (${res.status})`);
      if (res.status === 404) {
        throw new ApiError(
          `Pi Core does not expose POST /mode at ${root}. Set the Raspberry Pi Core URL (port 8090) in Settings.`,
          404
        );
      }
      throw error;
    }
    const data = await res.json().catch(() => ({ success: true }));
    const normalizedState = data.state
      ? normalizeRobotMode(data.state)
      : (mode === 'FOLLOW' ? 'moving' : mode === 'INTERACT' ? 'interacting' : 'stopped');
    return {
      success: data.success !== false,
      state: normalizedState,
      ...data,
    };
  },

  /**
   * Emergency stop — highest priority safety command from dashboard (POST /stop)
   */
  async emergencyStop(baseUrl: string): Promise<CommandResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/stop`, {
      method: 'POST',
      body: JSON.stringify({}),
    });
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Stop command failed (${res.status})`);
    }
    const data = await res.json().catch(() => ({ success: true }));
    return {
      success: data.success !== false,
      state: 'stopped',
      ...data,
    };
  },

  /**
   * Audio subsystem status on Pi Core (GET /audio/status)
   */
  async getAudioStatus(baseUrl: string): Promise<AudioStatusResponse> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/audio/status`, { method: 'GET' }, 2000);
    if (!res.ok) {
      throw new ApiError(`Audio status check failed (${res.status})`, res.status);
    }
    return res.json();
  },

  /**
   * Start audio playback/recording on Pi Core (POST /audio/start)
   */
  async startAudio(baseUrl: string): Promise<CommandResponse> {
    const root = normalizeBaseUrl(baseUrl);
    console.log('[ELO-VOICE] POST /audio/start');
    const res = await requestWithTimeout(`${root}/audio/start`, {
      method: 'POST',
      body: JSON.stringify({}),
    });
    console.log(`[ELO-VOICE] POST /audio/start -> status=${res.status}`);
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Audio start failed (${res.status})`);
    }
    return res.json().catch(() => ({ success: true }));
  },

  /**
   * Stop audio playback/recording on Pi Core (POST /audio/stop)
   */
  async stopAudio(baseUrl: string): Promise<CommandResponse> {
    const root = normalizeBaseUrl(baseUrl);
    console.log('[ELO-VOICE] POST /audio/stop');
    const res = await requestWithTimeout(`${root}/audio/stop`, {
      method: 'POST',
      body: JSON.stringify({}),
    });
    console.log(`[ELO-VOICE] POST /audio/stop -> status=${res.status}`);
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Audio stop failed (${res.status})`);
    }
    return res.json().catch(() => ({ success: true }));
  },

  /**
   * Start active interaction session on Pi Core (POST /interaction/start)
   */
  async startInteraction(baseUrl: string): Promise<CommandResponse> {
    const root = normalizeBaseUrl(baseUrl);
    console.log('[ELO-VOICE] POST /interaction/start');
    const res = await requestWithTimeout(`${root}/interaction/start`, {
      method: 'POST',
      body: JSON.stringify({}),
    });
    console.log(`[ELO-VOICE] POST /interaction/start -> status=${res.status}`);
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Interaction start failed (${res.status})`);
    }
    return res.json().catch(() => ({ success: true }));
  },

  /**
   * End active interaction session on Pi Core (POST /interaction/end)
   */
  async endInteraction(baseUrl: string): Promise<CommandResponse> {
    const root = normalizeBaseUrl(baseUrl);
    console.log('[ELO-VOICE] POST /interaction/end');
    const res = await requestWithTimeout(`${root}/interaction/end`, {
      method: 'POST',
      body: JSON.stringify({}),
    });
    console.log(`[ELO-VOICE] POST /interaction/end -> status=${res.status}`);
    if (!res.ok) {
      throw await apiErrorFromResponse(res, `Interaction end failed (${res.status})`);
    }
    return res.json().catch(() => ({ success: true }));
  },

  /** Laptop Mode status from the backend process running on this laptop. */
  async getLaptopAudioStatus(backendUrl: string): Promise<LaptopAudioStatusResponse> {
    const res = await requestWithTimeout(`${laptopBackendRoot(backendUrl)}/api/laptop-audio/status`, { method: 'GET' }, 2500);
    if (!res.ok) throw await apiErrorFromResponse(res, `Laptop audio status failed (${res.status})`);
    return res.json();
  },

  async startLaptopInteraction(backendUrl: string): Promise<CommandResponse> {
    const res = await requestWithTimeout(`${laptopBackendRoot(backendUrl)}/api/laptop-audio/session/start`, { method: 'POST' });
    if (!res.ok) throw await apiErrorFromResponse(res, `Laptop interaction start failed (${res.status})`);
    return { success: true, ...(await res.json().catch(() => ({}))) };
  },

  async endLaptopInteraction(backendUrl: string): Promise<CommandResponse> {
    const res = await requestWithTimeout(`${laptopBackendRoot(backendUrl)}/api/laptop-audio/session/end`, { method: 'POST' });
    if (!res.ok) throw await apiErrorFromResponse(res, `Laptop interaction end failed (${res.status})`);
    return { success: true, ...(await res.json().catch(() => ({}))) };
  },

  async startLaptopAudio(backendUrl: string): Promise<CommandResponse> {
    const res = await requestWithTimeout(`${laptopBackendRoot(backendUrl)}/api/laptop-audio/start`, { method: 'POST' });
    if (!res.ok) throw await apiErrorFromResponse(res, `Laptop audio start failed (${res.status})`);
    return { success: true, ...(await res.json().catch(() => ({}))) };
  },

  async stopLaptopAudio(backendUrl: string): Promise<CommandResponse> {
    const res = await requestWithTimeout(`${laptopBackendRoot(backendUrl)}/api/laptop-audio/stop`, { method: 'POST' });
    if (!res.ok) throw await apiErrorFromResponse(res, `Laptop audio stop failed (${res.status})`);
    return { success: true, ...(await res.json().catch(() => ({}))) };
  },

  async setLaptopMute(backendUrl: string, enabled: boolean): Promise<LaptopAudioStatusResponse> {
    const res = await requestWithTimeout(`${laptopBackendRoot(backendUrl)}/api/laptop-audio/mute`, {
      method: 'POST', body: JSON.stringify({ enabled }),
    });
    if (!res.ok) throw await apiErrorFromResponse(res, `Laptop microphone update failed (${res.status})`);
    return res.json();
  },

  // ─── Camera Endpoints ───

  /**
   * Camera system status from Pi Core (GET /camera/status)
   */
  async getCameraStatus(baseUrl: string): Promise<CameraStatus> {
    const root = normalizeBaseUrl(baseUrl);
    const res = await requestWithTimeout(`${root}/camera/status`, { method: 'GET' }, 2000);
    if (!res.ok) {
      throw new ApiError(`Camera status check failed (${res.status})`, res.status);
    }
    const data = await res.json();
    return {
      available: data.available ?? false,
      streaming: data.streaming ?? false,
      width: typeof data.width === 'number' ? data.width : 640,
      height: typeof data.height === 'number' ? data.height : 480,
      fps: typeof data.fps === 'number' ? data.fps : 10,
      format: data.format ?? 'mjpeg',
      local_only: data.local_only ?? true,
    };
  },

  /**
   * Constructs the MJPEG stream URL for the camera (GET /camera/stream)
   * Note: Not supported on React Native native image view. Use /camera/frame.
   */
  getCameraStreamUrl(baseUrl: string): string {
    return `${normalizeBaseUrl(baseUrl)}/camera/stream`;
  },

  /**
   * Constructs a URL for a single JPEG frame with cache-busting (GET /camera/frame)
   * Canonical native mobile transport.
   */
  getCameraFrameUrl(baseUrl: string): string {
    return `${normalizeBaseUrl(baseUrl)}/camera/frame?ts=${Date.now()}`;
  },

  /**
   * Checks if camera stream is reachable (lightweight HEAD request)
   */
  async checkCameraStream(baseUrl: string): Promise<boolean> {
    const root = normalizeBaseUrl(baseUrl);
    try {
      const res = await requestWithTimeout(`${root}/camera/status`, { method: 'GET' }, 2000);
      if (!res.ok) return false;
      const data = await res.json().catch(() => ({ available: false }));
      return data.available === true;
    } catch {
      return false;
    }
  },
};
