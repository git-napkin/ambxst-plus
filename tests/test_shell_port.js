const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const helperPath = new URL("../modules/services/MonitorGeometry.js", `file://${__filename}`);
const source = fs.readFileSync(helperPath, "utf8").replace(/^\.pragma library\s*/, "");
const api = {};
vm.runInNewContext(source, api);

// A 2560x1440 output at 1.25 scale rotated 90 degrees has a logical
// 1152x2048 workspace. The fallback works without the additive axctl fields.
assert.deepEqual(
    JSON.parse(JSON.stringify(api.logicalSize({ width: 2560, height: 1440, scale: 1.25, transform: 1 }))),
    { width: 1152, height: 2048 }
);
// The additive axctl dimensions are the unrotated logical dimensions. Applying
// the same transform gives the identical result, including its nonpositive
// scale fallback where axctl reports physical dimensions as logical values.
assert.deepEqual(
    JSON.parse(JSON.stringify(api.logicalSize({ width: 2560, height: 1440, logicalWidth: 2048, logicalHeight: 1152, scale: 1.25, transform: 1 }))),
    { width: 1152, height: 2048 }
);
assert.deepEqual(
    JSON.parse(JSON.stringify(api.logicalSize({ width: 2560, height: 1440, logicalWidth: 2560, logicalHeight: 1440, scale: 0, transform: 1 }))),
    { width: 1440, height: 2560 }
);
assert.deepEqual(
    JSON.parse(JSON.stringify(api.logicalSize({ width: 2560, height: 1440, scale: -1, transform: 1 }))),
    { width: 1440, height: 2560 }
);

// The axctl contract selects the visible special workspace when open. Preserve
// its name/address identity rather than collapsing all special workspaces to 0.
const activeWorkspace = api.workspaceReference("2");
const visibleSpecial = api.workspaceReference("special:music");
const otherSpecial = api.workspaceReference("special:notes");
assert.equal(activeWorkspace.id, 2);
assert.equal(visibleSpecial.id, 0);
assert.equal(api.workspaceMatches(api.workspaceReference("special:music"), visibleSpecial), true);
assert.equal(api.workspaceMatches(otherSpecial, visibleSpecial), false);
assert.equal(api.workspaceMatches(activeWorkspace, api.workspaceReference("2")), true);
const workspace57 = api.workspaceReference({ id: 0, name: "", address: "0xworkspace-a" });
assert.equal(api.workspaceMatches({ id: 0, address: "0xworkspace-a" }, workspace57), true);
assert.equal(api.workspaceMatches({ id: 0, address: "0xworkspace-b" }, workspace57), false);
assert.equal(api.workspaceMatches({ id: 3, address: "0xworkspace-a" }, { id: 3, address: "0xworkspace-b" }), false);

// A selected output wins over coordinate-based matching, and its selector
// origin is the crop origin even when another monitor lies to its left.
const monitors = [
    { id: "left", name: "DP-1", x: -1152, y: 0, width: 2304, height: 1800, scale: 2 },
    { id: "right", name: "HDMI-A-1", x: 0, y: 0, width: 2560, height: 1440, scale: 1.25, transform: 1 }
];
assert.equal(api.monitorForRegion(monitors, 120, 90, "HDMI-A-1").id, "right");
assert.equal(api.monitorForRegion(monitors, -400, 250, "").id, "left");
assert.deepEqual(
    JSON.parse(JSON.stringify(api.cropRect(120, 90, 101, 51, {
        ...monitors[1], captureWidth: 2560, captureHeight: 1440
    }, 100, 50))),
    { x: 50, y: 1289, width: 64, height: 126 }
);
// Axctl reports physical mode dimensions, an unrotated logical size, scale,
// and transform. grim -s 1 returns the physical mode-sized PNG.
const axctlMonitor = api.monitorDescriptor({
    name: "HEADLESS-1", width: 1280, height: 720, scale: 1.25,
    logical_width: 1024, logical_height: 576, transform: 1, x: 0, y: 0
});
assert.deepEqual(
    JSON.parse(JSON.stringify(axctlMonitor)),
    { name: "HEADLESS-1", x: 0, y: 0, scale: 1.25, transform: 1,
      logicalWidth: 1024, logicalHeight: 576, captureWidth: 1280, captureHeight: 720 }
);
assert.deepEqual(
    JSON.parse(JSON.stringify(api.logicalSize(axctlMonitor))),
    { width: 576, height: 1024 }
);
assert.deepEqual(
    JSON.parse(JSON.stringify(api.cropRect(0, 0, 576, 1024, axctlMonitor, 0, 0))),
    { x: 0, y: 0, width: 1280, height: 720 }
);
assert.equal(api.captureDimensionsMatch(axctlMonitor, 1280, 720), true);
assert.equal(api.captureDimensionsMatch(axctlMonitor, 1600, 900), false);

// Rotations 0 through 3 map full logical coverage into the native buffer.
// Mirrored transforms are unsupported and must fail closed.
for (const transform of [0, 1, 2, 3]) {
    const output = {
        ...api.monitorDescriptor({
            width: 1280, height: 720, scale: 1,
            logical_width: 1280, logical_height: 720, transform
        }),
        name: "output"
    };
    const size = api.logicalSize(output);
    assert.deepEqual(
        JSON.parse(JSON.stringify(api.cropRect(0, 0, size.width, size.height, output, 0, 0))),
        { x: 0, y: 0, width: 1280, height: 720 }
    );
}
assert.equal(api.cropRect(0, 0, 100, 100, {
    ...api.monitorDescriptor({ width: 1280, height: 720, scale: 1, transform: 4 }),
    x: 0, y: 0
}, 0, 0), null);
assert.equal(api.cropRect(0, 0, 100, 100, {
    ...api.monitorDescriptor({ width: 1280, height: 720, scale: 1, transform: 7 }),
    x: 0, y: 0
}, 0, 0), null);

// grim -s 1 on a rotated 1280x720 output returns the native 1280x720 buffer.
// Map logical rotated coordinates back into that unrotated capture buffer.
const rotatedCapture = {
    x: 0, y: 0, logicalWidth: 1024, logicalHeight: 576,
    scale: 1.25, transform: 1, captureWidth: 1280, captureHeight: 720
};
assert.deepEqual(
    JSON.parse(JSON.stringify(api.cropRect(0, 0, 576, 1024, rotatedCapture, 0, 0))),
    { x: 0, y: 0, width: 1280, height: 720 }
);
assert.deepEqual(
    JSON.parse(JSON.stringify(api.cropRect(0, 0, 100, 100, rotatedCapture, 0, 0))),
    { x: 0, y: 595, width: 125, height: 125 }
);

assert.equal(api.monitorForRegion(monitors, 0, 0, "removed"), null);
assert.equal(api.cropRect(-200, 10, 100, 100, monitors[1], 0, 0), null);
assert.deepEqual(JSON.parse(JSON.stringify(api.cropRect(-10, -4, 30, 20, monitors[1], 0, 0))),
    { x: 0, y: 2535, width: 20, height: 25 });

// Two same-app windows resolve by compositor address first and exact title
// second; ambiguous title-only candidates fail closed instead of showing the
// wrong window's preview.
const wa = { appId: "org.example.Editor", title: "alpha" };
const wb = { appId: "org.example.Editor", title: "beta" };
const wayland = { alpha: { token: "alpha-preview" }, beta: { token: "beta-preview" } };
const hypr = [
    { address: "0xA", wayland: wayland.alpha },
    { address: "0xB", wayland: wayland.beta }
];
assert.equal(api.toplevelForWindow({ address: "0xb", class: "org.example.Editor", title: "alpha" }, hypr, [wa, wb]).token, "beta-preview");
assert.equal(api.toplevelForWindow({ class: "ORG.EXAMPLE.EDITOR", title: "beta" }, [], [wa, wb]), wb);
assert.equal(api.toplevelForWindow({ class: "org.example.Editor", title: "same" }, [], [{ appId: "org.example.Editor", title: "same" }, { appId: "org.example.Editor", title: "same" }]), null);

console.log("shell upstream-port synthetic fixtures passed");
