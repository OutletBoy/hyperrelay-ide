/**
 * Rebuild Stream Payloads -- wire frame -> callback payload builders.
 *
 * Pure field mapping for the stream client's event branches, moved out of
 * rebuild_stream_client.js by opus55bridge D7 (modelsense, sec-9 size limit).
 * The client keeps every `case '<event>':` branch; only the object building
 * lives here.
 */

/**
 * model_refusal (opus55bridge-d): every field the plain-words card reads,
 * with the empty value when the server sent none.
 */
export function refusalPayload(data) {
    return {
        provider: data.provider || '',
        category: data.category || '',
        area: data.area || '',
        explanation: data.explanation || '',
        message: data.message || '',
        vendor_signal: data.vendor_signal || '',
        resend: data.resend || null,
    };
}
