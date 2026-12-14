.pragma library

function scaleFactor(value) {
    const scale = Number(value);
    return Number.isFinite(scale) && scale > 0 ? scale : 1;
}

function workspaceReference(value) {
    if (value && typeof value === "object") {
        const id = parseInt(value.id, 10);
        const name = String(value.name ?? "");
        const address = String(value.address ?? "");
        return {
            id: Number.isFinite(id) && id > 0 ? id : 0,
            name,
            address,
            identity: address || name || String(value.id ?? "")
        };
    }
    const identity = String(value ?? "");
    const id = parseInt(identity, 10);
    return {
        id: Number.isFinite(id) && id > 0 ? id : 0,
        name: identity,
        address: "",
        identity
    };
}

function workspaceMatches(leftValue, rightValue) {
    const left = workspaceReference(leftValue);
    const right = workspaceReference(rightValue);
    if (left.address && right.address)
        return left.address === right.address;
    if (left.id > 0 && right.id > 0)
        return left.id === right.id;
    return left.identity.length > 0 && left.identity === right.identity;
}

function logicalSize(monitor, screen) {
    const scale = scaleFactor(monitor?.scale);
    const width = Number(monitor?.logicalWidth) || (Number(monitor?.width ?? screen?.width) || 1920) / scale;
    const height = Number(monitor?.logicalHeight) || (Number(monitor?.height ?? screen?.height) || 1080) / scale;
    const rotated = Number(monitor?.transform || 0) % 2 === 1;
    return rotated ? { width: height, height: width } : { width, height };
}

function monitorForRegion(monitors, x, y, outputName) {
    if (outputName)
        return monitors.find(monitor => monitor.name === outputName) || null;
    return monitors.find(monitor => {
        const size = logicalSize(monitor);
        return x >= monitor.x && x < monitor.x + size.width && y >= monitor.y && y < monitor.y + size.height;
    }) || null;
}

function cropRect(x, y, width, height, monitor, originX, originY) {
    const scale = scaleFactor(monitor?.scale);
    const localX = x - (originX !== null && originX !== undefined ? originX : monitor.x);
    const localY = y - (originY !== null && originY !== undefined ? originY : monitor.y);
    const size = logicalSize(monitor);
    const left = Math.max(0, Math.round(localX * scale));
    const top = Math.max(0, Math.round(localY * scale));
    const right = Math.round(Math.min(size.width, localX + width) * scale);
    const bottom = Math.round(Math.min(size.height, localY + height) * scale);
    if (right <= left || bottom <= top)
        return null;
    return { x: left, y: top, width: right - left, height: bottom - top };
}

function toplevelForWindow(windowData, hyprlandWindows, waylandToplevels) {
    const address = String(windowData?.address ?? "").toLowerCase();
    if (address.length > 0) {
        const hyprlandWindow = hyprlandWindows.find(window => String(window.address ?? "").toLowerCase() === address);
        if (hyprlandWindow?.wayland)
            return hyprlandWindow.wayland;
    }

    const appId = String(windowData?.class ?? "").toLowerCase();
    const title = String(windowData?.title ?? "");
    const appMatches = appId.length > 0
        ? waylandToplevels.filter(window => String(window.appId ?? "").toLowerCase() === appId)
        : [];
    const appTitleMatches = title.length > 0 ? appMatches.filter(window => window.title === title) : [];
    if (appTitleMatches.length === 1)
        return appTitleMatches[0];
    if (appMatches.length === 1)
        return appMatches[0];

    const titleMatches = title.length > 0 ? waylandToplevels.filter(window => window.title === title) : [];
    return titleMatches.length === 1 ? titleMatches[0] : null;
}
