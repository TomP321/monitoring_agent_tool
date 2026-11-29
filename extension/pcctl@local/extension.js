import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import {PACKAGE_VERSION} from 'resource:///org/gnome/shell/misc/config.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {getInputSourceManager} from 'resource:///org/gnome/shell/ui/status/keyboard.js';

const VERSION = 4;
const OBJECT_PATH = '/local/pcctl/Shell';
const INTERFACE = `
<node>
    <interface name="local.pcctl.Shell">
        <property name="Version" type="u" access="read"/>
        <method name="ListWindows">
            <arg name="windows" type="s" direction="out"/>
        </method>
        <method name="GetState">
            <arg name="state" type="s" direction="out"/>
        </method>
        <method name="ActivateWindow">
            <arg name="id" type="u" direction="in"/>
            <arg name="success" type="b" direction="out"/>
        </method>
        <method name="CloseWindow">
            <arg name="id" type="u" direction="in"/>
            <arg name="success" type="b" direction="out"/>
        </method>
        <method name="MoveResizeWindow">
            <arg name="id" type="u" direction="in"/>
            <arg name="x" type="i" direction="in"/>
            <arg name="y" type="i" direction="in"/>
            <arg name="width" type="i" direction="in"/>
            <arg name="height" type="i" direction="in"/>
            <arg name="success" type="b" direction="out"/>
        </method>
        <method name="SetWindowState">
            <arg name="id" type="u" direction="in"/>
            <arg name="action" type="s" direction="in"/>
            <arg name="success" type="b" direction="out"/>
        </method>
        <method name="SetLayout">
            <arg name="index" type="u" direction="in"/>
            <arg name="success" type="b" direction="out"/>
        </method>
        <method name="SetOverlay">
            <arg name="options" type="s" direction="in"/>
            <arg name="success" type="b" direction="out"/>
        </method>
    </interface>
</node>`;

const WINDOW_TYPES = new Map([
    [Meta.WindowType.NORMAL, 'normal'],
    [Meta.WindowType.DIALOG, 'dialog'],
    [Meta.WindowType.MODAL_DIALOG, 'modal_dialog'],
    [Meta.WindowType.UTILITY, 'utility'],
]);

function reply(invocation, signature, operation) {
    try {
        invocation.return_value(new GLib.Variant(signature, [operation()]));
    } catch (error) {
        if (error instanceof Gio.DBusError)
            invocation.return_gerror(error);
        else
            invocation.return_dbus_error('local.pcctl.Shell.Error.Failed', String(error));
    }
}

function invalidArgs(message) {
    return new Gio.DBusError({code: Gio.DBusError.INVALID_ARGS, message});
}

function withWindow(invocation, id, operation) {
    reply(invocation, '(b)', () => {
        const window = global.display.list_all_windows().find(
            candidate => candidate.get_id() === id && !candidate.is_override_redirect());
        if (!window)
            return false;

        operation(window);
        return true;
    });
}

function isMaximized(window) {
    if (typeof window.is_maximized === 'function')
        return window.is_maximized();
    return window.get_maximized() === Meta.MaximizeFlags.BOTH;
}

function setMaximized(window, maximized) {
    const method = maximized ? window.maximize : window.unmaximize;
    // Mutter 48 takes direction flags. Newer versions maximize both axes by default.
    if (method.length === 0)
        method.call(window);
    else
        method.call(window, Meta.MaximizeFlags.BOTH);
}

const WINDOW_ACTIONS = new Map([
    ['minimize', window => window.minimize()],
    ['unminimize', window => window.unminimize()],
    ['maximize', window => setMaximized(window, true)],
    ['unmaximize', window => setMaximized(window, false)],
    ['fullscreen', window => window.make_fullscreen()],
    ['unfullscreen', window => window.unmake_fullscreen()],
    ['above', window => window.make_above()],
    ['unabove', window => window.unmake_above()],
]);

function setWindowState(window, action) {
    const operation = WINDOW_ACTIONS.get(action);
    if (operation) {
        operation(window);
        return;
    }

    const destination = /^(monitor|workspace):(\d+)$/.exec(action);
    if (!destination)
        throw invalidArgs(`Unknown window action: ${action}`);

    const [, kind, rawIndex] = destination;
    const index = Number(rawIndex);
    if (kind === 'monitor' && index < global.display.get_n_monitors()) {
        window.move_to_monitor(index);
    } else if (kind === 'workspace' && index < global.workspace_manager.get_n_workspaces()) {
        window.change_workspace_by_index(index, false);
    } else {
        throw invalidArgs(`Invalid ${kind} index: ${rawIndex}`);
    }
}

// ---------------------------------------------------------------------------------------------------------
// "An agent is using this computer" band: a coloured line and glow along the edges of the monitors an agent is
// watching or controlling (each in the colour of the agent using it), or of every monitor when none is named.
// It sits on the stage above everything, never takes input, and is left out of screenshots and screen casts
// that repaint the stage (which is how pcctl captures), so agents do not see their own indicator.

// Solid line and soft glow (fading towards the centre of the screen), in logical pixels for a monitor of the
// given height: 3 + 34 on a 1080p monitor, 4 + 45 on a 1440p one.
const bandLine = height => Math.max(3, Math.round(height / 400));
const bandGlow = height => Math.max(28, Math.round(height / 32));
const BAND_FADE_MS = 220;
const BAND_DEFAULT_TTL_MS = 8000;
const HEX_COLOR = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i;

const PcctlOverlay = GObject.registerClass(
class PcctlOverlay extends St.Widget {
    _init() {
        super._init({name: 'pcctl-overlay', reactive: false, can_focus: false, visible: false, opacity: 0});
        this.captureVisible = false;
        this._armed = false;
        this._stageIds = [];
        this._blind = false;
    }

    // A monitor is painted inside the stage's `paint-view` emission; screenshots and screen casts paint the
    // stage on their own, outside of it (or after the monitor's actors are done). So: `paint-view` arms the
    // band, the first paint that follows draws it and disarms, and every other paint leaves it out.
    // (Looking at the paint's framebuffer instead would be simpler, but a JavaScript reference to the
    // one-off framebuffer of each captured frame keeps its texture alive until the next garbage collection:
    // gigabytes of video memory within seconds.)
    watchStage(watch) {
        if (watch === (this._stageIds.length > 0))
            return;
        this._armed = false;
        if (!watch) {
            for (const id of this._stageIds)
                global.stage.disconnect(id);
            this._stageIds = [];
            return;
        }
        try {
            this._stageIds.push(global.stage.connect('paint-view', () => {
                this._armed = true;
            }));
            this._stageIds.push(global.stage.connect_after('paint-view', () => {
                this._armed = false;
            }));
            this._blind = false;
        } catch (error) {
            // Without the signal we cannot tell captures apart: better a band in screenshots than no band.
            console.warn(`pcctl: cannot watch stage paints, the band will show in captures: ${error}`);
            this._blind = true;
        }
    }

    vfunc_paint(paintContext) {
        if (!this.captureVisible && !this._blind) {
            if (!this._armed)
                return;
            this._armed = false;
        }
        super.vfunc_paint(paintContext);
    }

    vfunc_pick(_pickContext) {
        // Never a pointer target: everything underneath stays clickable.
    }
});

function bandPieces(width, height) {
    const line = bandLine(height), glow = bandGlow(height);
    return [
        // [x, y, width, height, kind]
        [0, 0, width, glow, 'top'],
        [0, height - glow, width, glow, 'bottom'],
        [0, 0, glow, height, 'left'],
        [width - glow, 0, glow, height, 'right'],
        [0, 0, width, line, 'line'],
        [0, height - line, width, line, 'line'],
        [0, line, line, height - 2 * line, 'line'],
        [width - line, line, line, height - 2 * line, 'line'],
    ];
}

function bandStyle(kind, [red, green, blue]) {
    const solid = `rgba(${red},${green},${blue},0.95)`;
    const strong = `rgba(${red},${green},${blue},0.42)`;
    const clear = `rgba(${red},${green},${blue},0)`;
    if (kind === 'line')
        return `background-color: ${solid};`;
    const vertical = kind === 'top' || kind === 'bottom';
    const outerFirst = kind === 'top' || kind === 'left';
    return `background-gradient-direction: ${vertical ? 'vertical' : 'horizontal'}; ` +
        `background-gradient-start: ${outerFirst ? strong : clear}; ` +
        `background-gradient-end: ${outerFirst ? clear : strong};`;
}

class Band {
    constructor() {
        this._root = new PcctlOverlay();
        this._root.add_constraint(new Clutter.BindConstraint({
            source: global.stage,
            coordinate: Clutter.BindCoordinate.ALL,
        }));
        global.stage.add_child(this._root);
        this._frames = [];
        this._areas = null;
        this._rgb = null;
        this._shown = false;
        this._unredirectDisabled = false;
        this._timeoutId = 0;
        this._monitorsChangedId = Main.layoutManager.connect('monitors-changed', () => this._rebuild());
        this._rebuild();
    }

    get state() {
        const hex = rgb => rgb ? `#${rgb.map(v => v.toString(16).padStart(2, '0')).join('')}` : null;
        return {
            visible: this._shown,
            color: hex(this._rgb),
            capture_visible: this._root.captureVisible,
            // the monitors framed right now: [x, y, colour] of each
            monitors: this._shown
                ? this._frames.filter(f => f.actor.visible).map(f => [f.x, f.y, hex(f.rgb ?? this._rgb)])
                : [],
        };
    }

    _rebuild() {
        this._root.destroy_all_children();
        this._frames = [];
        for (const monitor of Main.layoutManager.monitors) {
            const actor = new Clutter.Actor({
                x: monitor.x, y: monitor.y, width: monitor.width, height: monitor.height, reactive: false,
            });
            const pieces = [];
            for (const [x, y, width, height, kind] of bandPieces(monitor.width, monitor.height)) {
                const piece = new St.Widget({x, y, width, height, reactive: false});
                actor.add_child(piece);
                pieces.push([piece, kind]);
            }
            this._root.add_child(actor);
            this._frames.push({actor, pieces, x: monitor.x, y: monitor.y, rgb: null, styled: null});
        }
        this._apply();
    }

    // Which monitors are framed and in which colour. `this._areas` is null (every monitor, one colour) or a
    // list of [x, y, rgb]: the origin of a monitor on the desktop and the colour of the agent using it.
    _apply() {
        for (const frame of this._frames) {
            const area = this._areas?.find(a => a[0] === frame.x && a[1] === frame.y);
            frame.actor.visible = this._areas ? !!area : true;
            frame.rgb = area?.[2] ?? null;
            const rgb = frame.rgb ?? this._rgb;
            const key = rgb ? rgb.join(',') : null;
            if (rgb && key !== frame.styled) {
                frame.styled = key;
                for (const [piece, kind] of frame.pieces)
                    piece.set_style(bandStyle(kind, rgb));
            }
        }
    }

    _setUnredirect(disabled) {
        if (disabled === this._unredirectDisabled)
            return;
        this._unredirectDisabled = disabled;
        // A full-screen window that is scanned out directly would hide the band.
        try {
            if (typeof global.compositor?.disable_unredirect === 'function') {
                if (disabled)
                    global.compositor.disable_unredirect();
                else
                    global.compositor.enable_unredirect();
            } else if (disabled) {
                Meta.disable_unredirect_for_display(global.display);
            } else {
                Meta.enable_unredirect_for_display(global.display);
            }
        } catch (error) {
            console.warn(`pcctl: cannot change unredirection: ${error}`);
        }
    }

    _clearTimeout() {
        if (this._timeoutId) {
            GLib.source_remove(this._timeoutId);
            this._timeoutId = 0;
        }
    }

    show(rgb, ttlMs, captureVisible, areas = null) {
        this._rgb = rgb;
        this._areas = areas;
        this._apply();
        if (this._root.captureVisible !== captureVisible) {
            this._root.captureVisible = captureVisible;
            this._root.queue_redraw();
        }
        // Whoever asked may die without saying goodbye: the band never outlives its time to live.
        this._clearTimeout();
        this._timeoutId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ttlMs, () => {
            this._timeoutId = 0;
            this.hide();
            return GLib.SOURCE_REMOVE;
        });
        if (global.stage.get_last_child() !== this._root)
            global.stage.set_child_above_sibling(this._root, null);
        if (this._shown)
            return;
        this._shown = true;
        this._setUnredirect(true);
        this._root.watchStage(true);
        this._root.show();
        this._root.ease({
            opacity: 255,
            duration: BAND_FADE_MS,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD,
        });
    }

    hide() {
        this._clearTimeout();
        if (!this._shown)
            return;
        this._shown = false;
        this._root.ease({
            opacity: 0,
            duration: BAND_FADE_MS,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onStopped: finished => {
                if (!finished || this._shown)
                    return;
                this._root.hide();
                this._root.watchStage(false);
                this._setUnredirect(false);
            },
        });
    }

    destroy() {
        this._clearTimeout();
        Main.layoutManager.disconnect(this._monitorsChangedId);
        this._shown = false;
        this._root.remove_all_transitions();
        this._root.watchStage(false);
        this._setUnredirect(false);
        this._root.destroy();
    }
}

export default class PcctlBridge extends Extension {
    enable() {
        const dbus = Gio.DBusExportedObject.wrapJSObject(INTERFACE, this);
        dbus.export(Gio.DBus.session, OBJECT_PATH);
        this._dbus = dbus;
    }

    disable() {
        this._dbus?.unexport();
        this._dbus = null;
        this._band?.destroy();
        this._band = null;
    }

    get Version() {
        return VERSION;
    }

    ListWindowsAsync(_args, invocation) {
        reply(invocation, '(s)', () => {
            const display = global.display;
            const focusedWindow = display.get_focus_window();
            const tracker = Shell.WindowTracker.get_default();
            const windows = display.list_all_windows().filter(window =>
                !window.is_override_redirect() && WINDOW_TYPES.has(window.get_window_type()));

            // Mutter sorts from the bottom of the stack upward.
            return JSON.stringify(display.sort_windows_by_stacking(windows).reverse().map(window => {
                const {x, y, width, height} = window.get_frame_rect();
                return {
                    id: window.get_id(),
                    title: window.get_title(),
                    wm_class: window.get_wm_class(),
                    wm_class_instance: window.get_wm_class_instance(),
                    app_id: tracker.get_window_app(window)?.get_id() ?? null,
                    pid: window.get_pid(),
                    x,
                    y,
                    width,
                    height,
                    monitor: window.get_monitor(),
                    workspace: window.is_on_all_workspaces() ? -1 : window.get_workspace().index(),
                    focused: window === focusedWindow,
                    minimized: window.minimized,
                    maximized: isMaximized(window),
                    fullscreen: window.is_fullscreen(),
                    above: window.is_above(),
                    skip_taskbar: window.is_skip_taskbar(),
                    type: WINDOW_TYPES.get(window.get_window_type()),
                };
            }));
        });
    }

    GetStateAsync(_args, invocation) {
        reply(invocation, '(s)', () => {
            const display = global.display;
            const workspaces = global.workspace_manager;
            const [x, y, mods] = global.get_pointer();
            const {currentSource, inputSources} = getInputSourceManager();
            const primaryMonitor = display.get_primary_monitor();
            const monitors = [];
            for (let index = 0; index < display.get_n_monitors(); index++) {
                const geometry = display.get_monitor_geometry(index);
                monitors.push({
                    index,
                    x: geometry.x,
                    y: geometry.y,
                    width: geometry.width,
                    height: geometry.height,
                    scale: display.get_monitor_scale(index),
                    primary: index === primaryMonitor,
                });
            }

            return JSON.stringify({
                version: VERSION,
                focused_window_id: display.get_focus_window()?.get_id() ?? null,
                pointer: [x, y],
                pointer_mods: mods >>> 0,
                layout: {
                    index: currentSource?.index ?? -1,
                    id: currentSource?.id ?? null,
                    short_name: currentSource?.shortName ?? null,
                    sources: Object.values(inputSources).map(source => ({
                        index: source.index,
                        id: source.id,
                        type: source.type,
                        short_name: source.shortName,
                    })),
                },
                workspace: {
                    index: workspaces.get_active_workspace_index(),
                    count: workspaces.get_n_workspaces(),
                },
                overview: Main.overview.visible,
                locked: !!Main.screenShield?.locked,
                monitors,
                overlay: this._band?.state ?? {visible: false, color: null, capture_visible: false},
                shell_version: PACKAGE_VERSION,
            });
        });
    }

    ActivateWindowAsync([id], invocation) {
        withWindow(invocation, id, window => {
            if (window.minimized)
                window.unminimize();
            // A sticky window can be focused on the current workspace.
            const workspace = window.is_on_all_workspaces()
                ? global.workspace_manager.get_active_workspace()
                : window.get_workspace();
            Main.activateWindow(window, global.get_current_time(), workspace.index());
        });
    }

    CloseWindowAsync([id], invocation) {
        withWindow(invocation, id, window => window.delete(global.get_current_time()));
    }

    MoveResizeWindowAsync([id, x, y, width, height], invocation) {
        withWindow(invocation, id, window => {
            if ((width !== -1 && width <= 0) || (height !== -1 && height <= 0))
                throw invalidArgs('Width and height must be positive or -1');

            const frame = window.get_frame_rect();
            if (window.is_fullscreen())
                window.unmake_fullscreen();
            setMaximized(window, false);
            window.move_resize_frame(true,
                x === -1 ? frame.x : x,
                y === -1 ? frame.y : y,
                width === -1 ? frame.width : width,
                height === -1 ? frame.height : height);
        });
    }

    SetWindowStateAsync([id, action], invocation) {
        withWindow(invocation, id, window => setWindowState(window, action));
    }

    SetLayoutAsync([index], invocation) {
        reply(invocation, '(b)', () => {
            const source = getInputSourceManager().inputSources[index];
            if (!source)
                return false;

            source.activate(true);
            return true;
        });
    }

    SetOverlayAsync([json], invocation) {
        reply(invocation, '(b)', () => {
            let options;
            try {
                options = JSON.parse(json);
            } catch (_error) {
                throw invalidArgs('Options must be a JSON object');
            }
            if (options === null || typeof options !== 'object')
                throw invalidArgs('Options must be a JSON object');

            if (!options.visible) {
                this._band?.hide();
                return true;
            }

            const match = HEX_COLOR.exec(String(options.color ?? ''));
            if (!match)
                throw invalidArgs('color must look like #rrggbb');
            const ttl = Number(options.ttl_ms ?? BAND_DEFAULT_TTL_MS);
            if (!Number.isFinite(ttl) || ttl < 100 || ttl > 600000)
                throw invalidArgs('ttl_ms must be between 100 and 600000');

            // monitors: [[x, y] or [x, y, "#rrggbb"], ...] frames only those; without it, every monitor.
            const rgbOf = text => HEX_COLOR.exec(String(text ?? ''))?.slice(1).map(part => parseInt(part, 16));
            let areas = null;
            if (Array.isArray(options.monitors)) {
                areas = [];
                for (const entry of options.monitors) {
                    if (!Array.isArray(entry) || !Number.isFinite(entry[0]) || !Number.isFinite(entry[1]))
                        throw invalidArgs('monitors must be a list of [x, y] or [x, y, "#rrggbb"]');
                    areas.push([Math.round(entry[0]), Math.round(entry[1]), rgbOf(entry[2]) ?? null]);
                }
            }

            this._band ??= new Band();
            this._band.show(match.slice(1).map(part => parseInt(part, 16)), Math.round(ttl),
                !!options.capture_visible, areas);
            return true;
        });
    }
}
