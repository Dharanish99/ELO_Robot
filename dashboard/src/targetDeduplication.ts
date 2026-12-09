import { EloTarget } from './types';

const TRACKING_STATE_RANK: Record<string, number> = {
  tracked: 2,
  reacquiring: 1,
  lost: 0,
};

function preferCandidate(candidate: EloTarget, current: EloTarget): boolean {
  // A marker needs geometry. Keep the record with a box if only one has one.
  if (Boolean(candidate.bbox) !== Boolean(current.bbox)) {
    return Boolean(candidate.bbox);
  }

  // When Pi supplies frame times, prefer the freshest geometry for that ID.
  const candidateTime = candidate.frame_timestamp;
  const currentTime = current.frame_timestamp;
  if (candidateTime != null && currentTime != null && candidateTime !== currentTime) {
    return candidateTime > currentTime;
  }
  if ((candidateTime != null) !== (currentTime != null)) {
    return candidateTime != null;
  }

  const candidateRank = TRACKING_STATE_RANK[candidate.tracking_state || 'tracked'] ?? 0;
  const currentRank = TRACKING_STATE_RANK[current.tracking_state || 'tracked'] ?? 0;
  if (candidateRank !== currentRank) return candidateRank > currentRank;

  return (candidate.confidence ?? -1) > (current.confidence ?? -1);
}

/** Keep one current detection per Pi target ID before rendering or counting. */
export function dedupeTargetsById(targets: EloTarget[]): EloTarget[] {
  const unique = new Map<string, EloTarget>();

  for (const target of targets) {
    const id = String(target.id);
    const normalized = id === target.id ? target : { ...target, id };
    const current = unique.get(id);
    if (!current || preferCandidate(normalized, current)) {
      unique.set(id, normalized);
    }
  }

  return Array.from(unique.values());
}
