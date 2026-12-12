/** Cassandra HMS: name in the browser tab, user menu without vendor links, About dialog. */
import { registry } from "@web/core/registry";
import { Component } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { session } from "@web/session";

const BRAND = "Cassandra HMS";

// 1. Browser tab title: "Cassandra HMS - Reservations" instead of the vendor name.
const services = registry.category("services");
const titleService = services.get("title");
services.add(
    "title",
    {
        ...titleService,
        start(env, deps) {
            const svc = titleService.start(env, deps);
            svc.setParts({ brand: BRAND });
            return svc;
        },
    },
    { force: true }
);

// 2. User menu: drop the vendor support and vendor account entries.
const userMenu = registry.category("user_menuitems");
for (const key of ["support", "odoo_account"]) {
    if (userMenu.contains(key)) {
        userMenu.remove(key);
    }
}

// 3. "About Cassandra HMS": the one place that credits the open-source base.
export class CassandraAboutDialog extends Component {
    static template = "cassandra_branding.AboutDialog";
    static components = { Dialog };
    static props = { close: Function };
    get version() {
        return (session.server_version_info || []).slice(0, 2).join(".");
    }
}

userMenu.add("cassandra_about", (env) => ({
    type: "item",
    id: "cassandra_about",
    description: `About ${BRAND}`,
    callback: () => env.services.dialog.add(CassandraAboutDialog),
    sequence: 55,
}));
