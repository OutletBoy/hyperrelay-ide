import { getActiveAgentContext } from '../customizations-shared.js';
import {
    archiveHeartbeatPin,
    buildHeartbeatPinSourceIndex,
    extractHeartbeatPin,
    getHeartbeatPinSourceKey,
    listHeartbeatPins as listHeartbeatPinsFromApi,
    sortPinsForDisplay,
    updateHeartbeatPin,
} from '../../../../services/heartbeat-pins-api.js';

async function listHeartbeatPins({ chatFile, includeArchived = false } = {}) {
    const activeChatFile = String(chatFile || getActiveAgentContext().chatFile || 'default.json').trim() || 'default.json';
    return listHeartbeatPinsFromApi({ chatFile: activeChatFile, includeArchived });
}

export {
    archiveHeartbeatPin,
    buildHeartbeatPinSourceIndex,
    extractHeartbeatPin,
    getHeartbeatPinSourceKey,
    listHeartbeatPins,
    sortPinsForDisplay,
    updateHeartbeatPin,
};
