.pragma library

const MAX_DIMENSION = 8192;
const MAX_PIXELS = 16777216;
const MAX_TTL_MS = 30000;

function _positiveInteger(value) {
    return Number.isInteger(value) && value > 0;
}

function _sameCaptureContext(binding, current) {
    if (!binding || typeof binding !== "object" || !current || typeof current !== "object"
            || current.locked !== false
            || typeof binding.sessionId !== "string" || !binding.sessionId
            || binding.sessionId !== current.sessionId
            || !Number.isInteger(binding.generation) || binding.generation !== current.generation
            || typeof binding.target !== "string" || !binding.target || binding.target.length > 128
            || binding.target !== current.target
            || !Number.isInteger(binding.targetRevision) || binding.targetRevision < 0
            || binding.targetRevision !== current.targetRevision
            || typeof binding.outputIdentity !== "string" || !binding.outputIdentity
            || binding.outputIdentity.length > 512
            || binding.outputIdentity !== current.outputIdentity
            || !_positiveInteger(binding.width) || binding.width > MAX_DIMENSION
            || !_positiveInteger(binding.height) || binding.height > MAX_DIMENSION
            || binding.width * binding.height > MAX_PIXELS)
        return false;
    const geometry = current.outputGeometry;
    return !!geometry && geometry.captureWidth === binding.width
        && geometry.captureHeight === binding.height;
}

function matches(reference, current, now) {
    return _sameCaptureContext(reference, current)
        && Number.isFinite(now)
        && Number.isFinite(reference.createdAt)
        && Number.isFinite(reference.expiresAt)
        && reference.expiresAt > reference.createdAt
        && now < reference.expiresAt;
}

function commit(binding, success, latestCaptureAttempt, current, now, ttlMs, opaqueReference) {
    if (success !== true || !binding || binding.action !== "capture.named_output"
            || binding.phase !== "complete"
            || !Number.isInteger(binding.captureAttemptGeneration)
            || binding.captureAttemptGeneration !== latestCaptureAttempt
            || !_sameCaptureContext(binding, current)
            || !Number.isFinite(now) || !Number.isFinite(ttlMs) || ttlMs <= 0 || ttlMs > MAX_TTL_MS
        || typeof opaqueReference !== "string" || !/^[0-9a-f]{32}$/.test(opaqueReference))
        return null;
    return Object.freeze({
        reference: opaqueReference,
        sessionId: binding.sessionId,
        generation: binding.generation,
        target: binding.target,
        targetRevision: binding.targetRevision,
        outputIdentity: binding.outputIdentity,
        width: binding.width,
        height: binding.height,
        createdAt: now,
        expiresAt: now + ttlMs
    });
}

function complete(binding, message, latestCaptureAttempt, current, now, ttlMs, opaqueReference) {
    if (!binding || binding.action !== "capture.named_output"
            || !message || message.type !== "complete" || message.handle !== binding.handle)
        return { handled: false, reference: null, clear: false };
    if (binding.captureAttemptGeneration !== latestCaptureAttempt)
        return { handled: true, reference: null, clear: false };
    if (message.success !== true || binding.phase !== "complete")
        return { handled: true, reference: null, clear: true };
    const referenceId = message.captureId;
    const reference = commit(binding, true, latestCaptureAttempt, current, now, ttlMs,
        referenceId);
    return { handled: true, reference: reference, clear: !reference };
}
