/** Cassandra HMS themes: the user's theme is a class on <body>; "Theme" in the user menu switches it. */
import { registry } from "@web/core/registry";
import { session } from "@web/session";
import { Component } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { rpc } from "@web/core/network/rpc";

const THEMES = session.hms_themes || [["sigiriya", "Sigiriya"]];

export function applyTheme(theme) {
    for (const [key] of THEMES) {
        document.body.classList.remove(`o_hms_theme_${key}`);
    }
    document.body.classList.add(`o_hms_theme_${theme || "sigiriya"}`);
    document.documentElement.dataset.hmsTheme = theme || "sigiriya";
}

registry.category("services").add("cassandra_theme", {
    start() {
        applyTheme(session.hms_theme);
        return { apply: applyTheme };
    },
});

export class ThemeDialog extends Component {
    static template = "cassandra_themes.ThemeDialog";
    static components = { Dialog };
    static props = { close: Function };
    setup() {
        this.themes = THEMES;
        this.current = session.hms_theme || "sigiriya";
    }
    async pick(theme) {
        const saved = await rpc("/web/dataset/call_kw/res.users/hms_set_theme", {
            model: "res.users", method: "hms_set_theme", args: [theme], kwargs: {},
        });
        session.hms_theme = saved;
        applyTheme(saved);
        this.props.close();
    }
}

registry.category("user_menuitems").add("cassandra_theme", (env) => ({
    type: "item",
    id: "cassandra_theme",
    description: "Theme",
    callback: () => env.services.dialog.add(ThemeDialog),
    sequence: 45,
}));
