export class SSEParser {
    constructor() {
        this._buffer = '';
    }

    feed(chunk) {
        if (typeof chunk !== 'string' || chunk.length === 0) return [];

        this._buffer += chunk.replace(/\r\n/g, '\n').replace(/\r/g, '\n');

        const out = [];
        while (true) {
            const sepIndex = this._buffer.indexOf('\n\n');
            if (sepIndex === -1) break;

            const block = this._buffer.slice(0, sepIndex);
            this._buffer = this._buffer.slice(sepIndex + 2);

            const parsed = this._parseBlock(block);
            if (parsed) out.push(parsed);
        }
        return out;
    }

    flush() {
        const block = this._buffer.trim();
        this._buffer = '';
        const parsed = this._parseBlock(block);
        return parsed ? [parsed] : [];
    }

    _parseBlock(block) {
        if (!block || !block.trim()) return null;

        const lines = block.split('\n');
        let eventType = 'message';
        const dataLines = [];

        for (const line of lines) {
            if (line.startsWith('event:')) {
                eventType = line.slice(6).trim() || eventType;
                continue;
            }
            if (line.startsWith('data:')) {
                dataLines.push(line.slice(5).trimStart());
                continue;
            }
        }

        if (dataLines.length === 0) return null;

        const dataRaw = dataLines.join('\n').trim();
        if (!dataRaw || dataRaw === '[DONE]') return null;

        let data;
        try {
            data = JSON.parse(dataRaw);
        } catch {
            data = { raw: dataRaw };
        }

        return { eventType, data };
    }
}
