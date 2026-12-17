import json
import os
import socket
import struct
import threading
import time

import routeros_api
from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem
from kivy.uix.textinput import TextInput


BACKGROUND = (0.055, 0.075, 0.105, 1)
PANEL = (0.09, 0.12, 0.16, 1)
ACCENT = (0.13, 0.55, 0.88, 1)
TEXT = (0.9, 0.93, 0.97, 1)
MUTED = (0.63, 0.69, 0.76, 1)

Window.clearcolor = BACKGROUND


def make_label(text="", size=14, color=TEXT, **kwargs):
    return Label(
        text=str(text),
        font_size=dp(size),
        color=color,
        halign="left",
        valign="middle",
        **kwargs
    )


def make_button(text, callback, height=42, color=ACCENT):
    button = Button(
        text=text,
        size_hint_y=None,
        height=dp(height),
        background_normal="",
        background_color=color,
        color=TEXT,
        font_size=dp(14),
    )
    button.bind(on_release=callback)
    return button


class WinBoxApp(App):
    def build(self):
        self.title = "Aden Tech WinBox"
        self._api_lock = threading.RLock()
        self.pool = None
        self.api = None
        self.connected_router = None
        self.saved_routers_error = None
        self.neighbors = {}
        self._scan_event = None
        self._scan_thread = None
        self._saved_routers = self._load_saved_routers()

        root = BoxLayout(orientation="vertical", spacing=dp(6), padding=dp(8))
        root.add_widget(self._build_status_bar())
        self.tabs = TabbedPanel(
            do_default_tab=False,
            tab_width=dp(125),
            background_color=PANEL,
            border=(0, 0, 0, 0),
        )
        self._build_tabs()
        root.add_widget(self.tabs)
        if self.saved_routers_error:
            Clock.schedule_once(
                lambda _dt: self._show_error(self.saved_routers_error), 0
            )
        return root

    def _build_status_bar(self):
        bar = BoxLayout(
            size_hint_y=None, height=dp(44), spacing=dp(8), padding=(dp(10), 0)
        )
        bar.add_widget(
            make_label("DISCONNECTED", color=MUTED, size=13)
        )
        self.status_label = bar.children[0]
        bar.add_widget(
            make_button("Disconnect", self.disconnect, height=34, color=(0.42, 0.17, 0.2, 1))
        )
        return bar

    def _build_tabs(self):
        tab_builders = [
            ("Neighbors & IP", self._build_neighbors_tab),
            ("Resources", self._build_resources_tab),
            ("Interfaces", self._build_interfaces_tab),
            ("IP & DHCP", self._build_ip_tab),
            ("Active Users", self._build_users_tab),
            ("Command", self._build_command_tab),
            ("Logs", self._build_logs_tab),
        ]
        first_item = None
        for title, builder in tab_builders:
            item = TabbedPanelItem(text=title)
            item.add_widget(builder())
            self.tabs.add_widget(item)
            if first_item is None:
                first_item = item
        self.tabs.switch_to(first_item)

    def _scroll_content(self, spacing=dp(8), padding=dp(8)):
        content = GridLayout(
            cols=1,
            spacing=spacing,
            padding=padding,
            size_hint_y=None,
        )
        content.bind(minimum_height=content.setter("height"))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(content)
        return scroll, content

    def _build_neighbors_tab(self):
        scroll, content = self._scroll_content()
        content.add_widget(
            make_label(
                "Discover MikroTik routers on the local network, then tap a device to fill the connection form.",
                size=13,
                color=MUTED,
                size_hint_y=None,
                height=dp(46),
            )
        )
        content.add_widget(make_button("Scan Neighbors", self.scan_neighbors))
        self.neighbor_list = BoxLayout(
            orientation="vertical", spacing=dp(5), size_hint_y=None
        )
        self.neighbor_list.bind(minimum_height=self.neighbor_list.setter("height"))
        content.add_widget(self.neighbor_list)
        content.add_widget(make_label("Router connection", size=18, size_hint_y=None, height=dp(32)))
        self.router_name = self._input("Router name")
        self.router_host = self._input("IP / Host")
        self.router_port = self._input("API port", text="8728", input_filter="int")
        self.router_username = self._input("Username", text="admin")
        self.router_password = self._input("Password", password=True)
        for widget in (
            self.router_name,
            self.router_host,
            self.router_port,
            self.router_username,
            self.router_password,
        ):
            content.add_widget(widget)
        content.add_widget(make_button("Connect API", self.connect_api))
        content.add_widget(make_label("Saved routers", size=18, size_hint_y=None, height=dp(32)))
        self.saved_router_list = BoxLayout(
            orientation="vertical", spacing=dp(5), size_hint_y=None
        )
        self.saved_router_list.bind(
            minimum_height=self.saved_router_list.setter("height")
        )
        content.add_widget(self.saved_router_list)
        self._render_saved_routers()
        return scroll

    def _build_resources_tab(self):
        scroll, content = self._scroll_content()
        content.add_widget(make_button("Refresh Resources", lambda *_: self._refresh_resources()))
        self.resources_output = self._output_label()
        content.add_widget(self.resources_output)
        return scroll

    def _build_interfaces_tab(self):
        scroll, content = self._scroll_content()
        content.add_widget(make_button("Refresh Interfaces", lambda *_: self._refresh_interfaces()))
        self.interfaces_output = self._output_label()
        content.add_widget(self.interfaces_output)
        return scroll

    def _build_ip_tab(self):
        scroll, content = self._scroll_content()
        content.add_widget(make_button("Refresh IP & DHCP", lambda *_: self._refresh_ip()))
        self.ip_output = self._output_label()
        content.add_widget(self.ip_output)
        return scroll

    def _build_users_tab(self):
        scroll, content = self._scroll_content()
        content.add_widget(make_button("Refresh Active Users", lambda *_: self._refresh_users()))
        self.users_output = BoxLayout(
            orientation="vertical", spacing=dp(5), size_hint_y=None
        )
        self.users_output.bind(minimum_height=self.users_output.setter("height"))
        content.add_widget(self.users_output)
        return scroll

    def _build_command_tab(self):
        scroll, content = self._scroll_content()
        content.add_widget(
            make_label(
                "Enter a RouterOS resource path, action, and optional key=value arguments.",
                size=13,
                color=MUTED,
                size_hint_y=None,
                height=dp(38),
            )
        )
        self.command_input = self._input(
            "Example: /ip/hotspot/user print", multiline=False
        )
        content.add_widget(self.command_input)
        presets = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(5))
        for title, command in (
            ("Hotspot Users", "/ip/hotspot/user print"),
            ("Routes", "/ip/route print"),
            ("Firewall", "/ip/firewall/filter print"),
        ):
            presets.add_widget(
                make_button(
                    title,
                    lambda _button, value=command: self._run_preset(value),
                    height=42,
                )
            )
        content.add_widget(presets)
        actions = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(5))
        actions.add_widget(make_button("Run", self.run_command))
        actions.add_widget(make_button("Clear", self.clear_command, color=(0.25, 0.29, 0.34, 1)))
        content.add_widget(actions)
        self.command_output = self._output_label()
        content.add_widget(self.command_output)
        return scroll

    def _build_logs_tab(self):
        scroll, content = self._scroll_content()
        content.add_widget(make_button("Refresh Logs", lambda *_: self._refresh_logs()))
        self.logs_output = self._output_label()
        content.add_widget(self.logs_output)
        return scroll

    def _input(self, hint, text="", password=False, **kwargs):
        return TextInput(
            hint_text=hint,
            text=text,
            password=password,
            multiline=kwargs.pop("multiline", False),
            size_hint_y=None,
            height=dp(44),
            padding=(dp(10), dp(10)),
            background_color=PANEL,
            foreground_color=TEXT,
            hint_text_color=MUTED,
            cursor_color=TEXT,
            font_size=dp(14),
            **kwargs
        )

    def _output_label(self):
        label = make_label(
            "Connect to a router to load data.",
            size=13,
            color=MUTED,
            size_hint_y=None,
        )
        label.bind(
            width=lambda widget, width: setattr(widget, "text_size", (width, None)),
            texture_size=lambda widget, size: setattr(widget, "height", size[1] + dp(12)),
        )
        label.text_size = (Window.width - dp(36), None)
        return label

    def _load_saved_routers(self):
        path = self._saved_routers_path()
        try:
            with open(path, "r", encoding="utf-8") as saved_file:
                data = json.load(saved_file)
            if not isinstance(data, list):
                raise ValueError("Saved routers data must be a list.")
            routers = [item for item in data if isinstance(item, dict)]
            if len(routers) != len(data):
                self.saved_routers_error = "Some invalid entries in saved_routers.json were ignored."
            return routers
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            self.saved_routers_error = "Could not read saved_routers.json: {}".format(error)
            return []

    def _saved_routers_path(self):
        return os.path.join(self.user_data_dir, "saved_routers.json")

    def _save_routers(self):
        path = self._saved_routers_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temporary_path = path + ".tmp"
        with open(temporary_path, "w", encoding="utf-8") as saved_file:
            json.dump(self._saved_routers, saved_file, indent=2)
        os.replace(temporary_path, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _render_saved_routers(self):
        if not hasattr(self, "saved_router_list"):
            return
        self.saved_router_list.clear_widgets()
        for router in self._saved_routers:
            row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(5))
            label = make_label(
                "{} ({})".format(router.get("name") or "Router", router.get("host", "")),
                size=12,
            )
            row.add_widget(label)
            row.add_widget(
                make_button(
                    "Fill",
                    lambda _button, item=router: self._fill_router(item),
                    height=38,
                    color=(0.25, 0.29, 0.34, 1),
                )
            )
            row.add_widget(
                make_button(
                    "Connect",
                    lambda _button, item=router: self._connect_saved(item),
                    height=38,
                )
            )
            self.saved_router_list.add_widget(row)

    def _fill_router(self, router):
        self.router_name.text = str(router.get("name", ""))
        self.router_host.text = str(router.get("host", ""))
        self.router_port.text = str(router.get("port", 8728))
        self.router_username.text = str(router.get("username", "admin"))
        self.router_password.text = str(router.get("password", ""))

    def _connect_saved(self, router):
        self._fill_router(router)
        self._connect_with_details(dict(router))

    def connect_api(self, *_):
        details = {
            "name": self.router_name.text.strip(),
            "host": self.router_host.text.strip(),
            "port": self.router_port.text.strip() or "8728",
            "username": self.router_username.text.strip() or "admin",
            "password": self.router_password.text,
        }
        self._connect_with_details(details)

    def _connect_with_details(self, details):
        if not details.get("host") or not details.get("username"):
            self._show_error("Enter a router host and username.")
            return
        try:
            details["port"] = int(details.get("port", 8728))
            if not 1 <= details["port"] <= 65535:
                raise ValueError
        except (TypeError, ValueError):
            self._show_error("API port must be a number from 1 to 65535.")
            return
        self.status_label.text = "CONNECTING..."
        self._run_worker(self._connect_worker, details)

    def _connect_worker(self, details):
        new_pool = None
        try:
            new_pool = routeros_api.RouterOsApiPool(
                details["host"],
                username=details["username"],
                password=details.get("password", ""),
                port=details["port"],
                plaintext_login=True,
                use_ssl=False,
                ssl_verify=True,
                ssl_verify_hostname=True,
            )
            new_pool.set_timeout(8)
            new_api = new_pool.get_api()
            identity_rows = new_api.get_resource("/system/identity").get()
            identity = identity_rows[0].get("name", "Router") if identity_rows else "Router"
            with self._api_lock:
                old_pool = self.pool
                self.pool = new_pool
                self.api = new_api
                self.connected_router = dict(details, identity=identity)
                new_pool = None
            if old_pool:
                try:
                    old_pool.disconnect()
                except Exception:
                    pass
            self._remember_router(details)
            Clock.schedule_once(
                lambda _dt: self._connection_succeeded(identity, details), 0
            )
        except Exception as error:
            if new_pool:
                try:
                    new_pool.disconnect()
                except Exception:
                    pass
            Clock.schedule_once(
                lambda _dt, message=str(error): self._connection_failed(message), 0
            )

    def _remember_router(self, details):
        entry = {
            "name": details.get("name") or details["host"],
            "host": details["host"],
            "port": details["port"],
            "username": details["username"],
            "password": details.get("password", ""),
        }
        self._saved_routers = [
            saved
            for saved in self._saved_routers
            if not (
                saved.get("host") == entry["host"]
            and str(saved.get("port", 8728)) == str(entry["port"])
            )
        ]
        self._saved_routers.insert(0, entry)
        self._saved_routers = self._saved_routers[:20]
        try:
            self._save_routers()
            Clock.schedule_once(lambda _dt: self._render_saved_routers(), 0)
        except OSError as error:
            Clock.schedule_once(
                lambda _dt, message=str(error): self._show_error(
                    "Router connected, but the saved router list could not be written: "
                    + message
                ),
                0,
            )

    def _connection_succeeded(self, identity, details):
        self.status_label.text = "CONNECTED: {} ({}:{})".format(
            identity, details["host"], details["port"]
        )
        self._refresh_resources()

    def _connection_failed(self, message):
        self.status_label.text = "DISCONNECTED"
        self._show_error("Could not connect to router:\n{}".format(message))

    def disconnect(self, *_):
        self._run_worker(self._disconnect_worker)

    def _disconnect_worker(self):
        with self._api_lock:
            pool = self.pool
            self.pool = None
            self.api = None
            self.connected_router = None
        if pool:
            try:
                pool.disconnect()
            except Exception as error:
                Clock.schedule_once(
                    lambda _dt, message=str(error): self._show_error(
                        "Error while disconnecting:\n{}".format(message)
                    ),
                    0,
                )
        Clock.schedule_once(lambda _dt: setattr(self.status_label, "text", "DISCONNECTED"), 0)

    def scan_neighbors(self, *_):
        if self._scan_thread and self._scan_thread.is_alive():
            return
        self.neighbors.clear()
        self.neighbor_list.clear_widgets()
        self.neighbor_list.add_widget(
            make_label("Listening for MNDP announcements...", size=12, color=MUTED, size_hint_y=None, height=dp(32))
        )
        self._scan_event = threading.Event()
        self._scan_thread = threading.Thread(
            target=self._scan_neighbors_worker,
            args=(self._scan_event,),
            daemon=True,
        )
        self._scan_thread.start()

    def _scan_neighbors_worker(self, stop_event):
        multicast_lock = self._acquire_multicast_lock()
        listener = None
        try:
            listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            listener.settimeout(0.5)
            listener.bind(("", 5678))
            try:
                membership = socket.inet_aton("224.0.0.1") + socket.inet_aton("0.0.0.0")
                listener.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
            except OSError:
                pass
            deadline = time.monotonic() + 8
            while not stop_event.is_set() and time.monotonic() < deadline:
                try:
                    packet, source = listener.recvfrom(4096)
                except socket.timeout:
                    continue
                neighbor = self._parse_mndp(packet, source[0])
                if neighbor:
                    key = neighbor.get("mac") or neighbor["ip"]
                    self.neighbors[key] = neighbor
                    Clock.schedule_once(
                        lambda _dt, item=neighbor: self._show_neighbor(item), 0
                    )
        except OSError as error:
            Clock.schedule_once(
                lambda _dt, message=str(error): self._show_error(
                    "Neighbor scan failed:\n{}".format(message)
                ),
                0,
            )
        finally:
            if listener:
                listener.close()
            self._release_multicast_lock(multicast_lock)
            Clock.schedule_once(lambda _dt: self._scan_finished(), 0)

    @staticmethod
    def _parse_mndp(packet, source_ip):
        fields = {}
        offset = 0
        names = {
            1: "mac",
            5: "identity",
            7: "version",
            11: "board",
        }
        while offset + 4 <= len(packet):
            field_type, field_length = struct.unpack_from("<HH", packet, offset)
            offset += 4
            if field_length > len(packet) - offset:
                break
            value = packet[offset : offset + field_length]
            offset += field_length
            field_name = names.get(field_type)
            if not field_name:
                continue
            if field_name == "mac":
                fields[field_name] = ":".join("{:02X}".format(byte) for byte in value)
            else:
                fields[field_name] = value.decode("utf-8", errors="replace").strip("\x00")
        if not fields:
            return None
        fields["ip"] = source_ip
        return fields

    @staticmethod
    def _acquire_multicast_lock():
        try:
            from jnius import autoclass

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            wifi = activity.getSystemService("wifi")
            lock = wifi.createMulticastLock("adentechwinbox-mndp")
            lock.setReferenceCounted(False)
            lock.acquire()
            return lock
        except Exception:
            return None

    @staticmethod
    def _release_multicast_lock(lock):
        if lock is None:
            return
        try:
            if lock.isHeld():
                lock.release()
        except Exception:
            pass

    def _show_neighbor(self, neighbor):
        if not self.neighbor_list.parent:
            return
        for child in list(self.neighbor_list.children):
            if getattr(child, "neighbor_key", None) == (neighbor.get("mac") or neighbor["ip"]):
                self.neighbor_list.remove_widget(child)
        title = neighbor.get("identity") or neighbor.get("ip", "Router")
        details = "{}  {}  {}  {}".format(
            neighbor.get("ip", ""),
            neighbor.get("mac", ""),
            neighbor.get("board", ""),
            neighbor.get("version", ""),
        )
        button = make_button("{}\n{}".format(title, details), lambda *_: self._fill_neighbor(neighbor), height=60, color=PANEL)
        button.neighbor_key = neighbor.get("mac") or neighbor["ip"]
        self.neighbor_list.add_widget(button)

    def _fill_neighbor(self, neighbor):
        self.router_name.text = neighbor.get("identity", "")
        self.router_host.text = neighbor.get("ip", "")

    def _scan_finished(self):
        if not self.neighbors:
            self.neighbor_list.clear_widgets()
            self.neighbor_list.add_widget(
                make_label("No MNDP neighbors found.", size=12, color=MUTED, size_hint_y=None, height=dp(32))
            )

    def _api_call(self, callback):
        with self._api_lock:
            if self.api is None:
                raise RuntimeError("Connect to a router first.")
            return callback(self.api)

    def _refresh_resources(self):
        def worker():
            resource_rows = self._api_call(
                lambda api: api.get_resource("/system/resource").get()
            )
            identity_rows = self._api_call(
                lambda api: api.get_resource("/system/identity").get()
            )
            resource = resource_rows[0] if resource_rows else {}
            identity = identity_rows[0].get("name", "N/A") if identity_rows else "N/A"
            values = (
                ("Identity", identity),
                ("RouterOS Version", resource.get("version", "N/A")),
                ("Board Name", resource.get("board-name", "N/A")),
                ("CPU Load", "{}%".format(resource.get("cpu-load", "N/A"))),
                ("Uptime", resource.get("uptime", "N/A")),
                ("Free Memory", self._format_bytes(resource.get("free-memory"))),
                ("Total Memory", self._format_bytes(resource.get("total-memory"))),
            )
            Clock.schedule_once(
                lambda _dt: setattr(
                    self.resources_output,
                    "text",
                    "\n".join("{}: {}".format(key, value) for key, value in values),
                ),
                0,
            )

        self._refresh(worker)

    def _refresh_interfaces(self):
        def worker():
            rows = self._api_call(
                lambda api: api.get_resource("/interface").get()
            )
            fields = ("name", "type", "running", "disabled", "rx-byte", "tx-byte")
            text = self._format_rows(rows, fields)
            Clock.schedule_once(lambda _dt: setattr(self.interfaces_output, "text", text), 0)

        self._refresh(worker)

    def _refresh_ip(self):
        def worker():
            addresses = self._api_call(
                lambda api: api.get_resource("/ip/address").get()
            )
            leases = self._api_call(
                lambda api: api.get_resource("/ip/dhcp-server/lease").get()
            )
            text = "IP ADDRESSES\n{}\n\nDHCP LEASES\n{}".format(
                self._format_rows(addresses, ("address", "network", "interface", "disabled")),
                self._format_rows(leases, ("address", "mac-address", "host-name", "status", "server")),
            )
            Clock.schedule_once(lambda _dt: setattr(self.ip_output, "text", text), 0)

        self._refresh(worker)

    def _refresh_users(self):
        def worker():
            hotspot = self._api_call(
                lambda api: api.get_resource("/ip/hotspot/active").get()
            )
            ppp = self._api_call(
                lambda api: api.get_resource("/ppp/active").get()
            )
            Clock.schedule_once(
                lambda _dt: self._render_users(hotspot, ppp), 0
            )

        self._refresh(worker)

    def _render_users(self, hotspot, ppp):
        self.users_output.clear_widgets()
        for title, path, rows in (
            ("HOTSPOT ACTIVE", "/ip/hotspot/active", hotspot),
            ("PPP ACTIVE", "/ppp/active", ppp),
        ):
            self.users_output.add_widget(
                make_label(title, size=16, size_hint_y=None, height=dp(32))
            )
            for row_data in rows:
                row = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(6))
                summary = "  ".join(
                    "{}: {}".format(key, row_data.get(key, ""))
                    for key in ("name", "address", "uptime", "service")
                    if row_data.get(key) is not None
                )
                row.add_widget(make_label(summary, size=12))
                session_id = row_data.get(".id")
                if session_id:
                    row.add_widget(
                        make_button(
                            "Kick",
                            lambda _button, item_id=session_id, item_path=path: self._kick_session(item_path, item_id),
                            height=38,
                            color=(0.58, 0.2, 0.22, 1),
                        )
                    )
                self.users_output.add_widget(row)
            if not rows:
                self.users_output.add_widget(
                    make_label("No active sessions.", size=12, color=MUTED, size_hint_y=None, height=dp(28))
                )

    def _kick_session(self, path, session_id):
        confirm = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(12))
        confirm.add_widget(make_label("Remove active session {}?".format(session_id)))
        actions = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
        popup = Popup(title="Confirm kick", content=confirm, size_hint=(0.8, 0.3))
        actions.add_widget(make_button("Cancel", lambda *_: popup.dismiss(), color=(0.25, 0.29, 0.34, 1)))
        actions.add_widget(make_button("Kick", lambda *_: (popup.dismiss(), self._remove_session(path, session_id)), color=(0.58, 0.2, 0.22, 1)))
        confirm.add_widget(actions)
        popup.open()

    def _remove_session(self, path, session_id):
        def worker():
            self._api_call(
                lambda api: api.get_resource(path).remove(id=session_id)
            )
            Clock.schedule_once(lambda _dt: self._refresh_users(), 0)

        self._refresh(worker)

    def _refresh_logs(self):
        def worker():
            rows = self._api_call(lambda api: api.get_resource("/log").get())
            text = self._format_rows(
                rows[-100:],
                ("time", "topics", "message"),
            )
            Clock.schedule_once(lambda _dt: setattr(self.logs_output, "text", text), 0)

        self._refresh(worker)

    def run_command(self, *_):
        command = self.command_input.text.strip()
        try:
            path, action, params = self._parse_command(command)
        except ValueError as error:
            self._show_error(str(error))
            return

        def worker():
            def execute(api):
                resource = api.get_resource(path)
                if action == "print":
                    return resource.get(**params)
                if action == "remove":
                    return resource.remove(**params)
                return resource.call(action, arguments=params)

            result = self._api_call(execute)
            output = json.dumps(result, indent=2, ensure_ascii=False, default=str)
            Clock.schedule_once(
                lambda _dt: setattr(self.command_output, "text", output), 0
            )

        self._refresh(worker)

    @staticmethod
    def _parse_command(command):
        parts = command.split()
        if len(parts) < 2 or not parts[0].startswith("/"):
            raise ValueError("Use: /resource/path action [key=value ...]")
        path = parts[0]
        if "//" in path or ".." in path:
            raise ValueError("Invalid resource path.")
        action = parts[1].lower()
        allowed_actions = {"print", "add", "set", "remove", "enable", "disable"}
        if action not in allowed_actions:
            raise ValueError("Supported actions: print, add, set, remove, enable, disable.")
        params = {}
        for argument in parts[2:]:
            if "=" not in argument:
                raise ValueError("Arguments must use key=value format.")
            key, value = argument.split("=", 1)
            if not key:
                raise ValueError("Argument keys cannot be empty.")
            params[key] = value
        if action in {"set", "remove", "enable", "disable"} and "numbers" not in params and "id" not in params:
            raise ValueError("{} requires numbers=<item-id>.".format(action))
        return path, action, params

    def _run_preset(self, command):
        self.command_input.text = command
        self.run_command()

    def clear_command(self, *_):
        self.command_input.text = ""
        self.command_output.text = ""

    def _refresh(self, worker):
        self._run_worker(self._guarded_worker, worker)

    def _guarded_worker(self, worker):
        try:
            worker()
        except Exception as error:
            message = str(error)
            Clock.schedule_once(
                lambda _dt: self._show_error(message or "The router request failed."),
                0,
            )

    @staticmethod
    def _run_worker(target, *args):
        threading.Thread(target=target, args=args, daemon=True).start()

    def _show_error(self, message):
        popup = Popup(
            title="Aden Tech WinBox",
            content=make_label(message, size=13),
            size_hint=(0.88, 0.36),
        )
        popup.open()

    @staticmethod
    def _format_rows(rows, fields):
        if not rows:
            return "No entries."
        return "\n\n".join(
            "\n".join(
                "{}: {}".format(field, row.get(field, "N/A"))
                for field in fields
            )
            for row in rows
        )

    @staticmethod
    def _format_bytes(value):
        try:
            amount = float(value)
        except (TypeError, ValueError):
            return "N/A"
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if amount < 1024 or unit == "TB":
                return "{:.1f} {}".format(amount, unit)
            amount /= 1024


if __name__ == "__main__":
    WinBoxApp().run()
