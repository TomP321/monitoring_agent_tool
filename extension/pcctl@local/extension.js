import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import {PACKAGE_VERSION} from 'resource:///org/gnome/shell/misc/config.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {getInputSourceManager} from 'resource:///org/gnome/shell/ui/status/keyboard.js';

const VERSION = 1;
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

export default class PcctlBridge extends Extension {
    enable() {
        const dbus = Gio.DBusExportedObject.wrapJSObject(INTERFACE, this);
        dbus.export(Gio.DBus.session, OBJECT_PATH);
        this._dbus = dbus;
    }

    disable() {
        this._dbus?.unexport();
        this._dbus = null;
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
}
