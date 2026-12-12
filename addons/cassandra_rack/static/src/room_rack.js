/** Cassandra HMS room rack: rooms × nights, drag a booking to another room (dates never change). */
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";

function addDays(iso, n) {
    const d = new Date(iso + "T00:00:00Z");
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
}

export class RoomRack extends Component {
    static template = "cassandra_rack.RoomRack";
    static components = { Layout };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            data: null,
            dateFrom: null,
            days: 14,
            building: false,
            drag: null,
            over: null,
            busy: false,
        });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.data = await this.orm.call("hms.reservation", "hms_rack_data", [
            this.state.dateFrom || false,
            this.state.days,
            this.state.building || false,
        ]);
        this.state.dateFrom = this.state.data.date_from;
    }

    // ---------------------------------------------------------------- layout
    dayLabel(iso) {
        const d = new Date(iso + "T00:00:00Z");
        return {
            dow: d.toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" }),
            day: d.toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" }),
        };
    }

    /** Cells of one room row: free nights and bookings spanning several nights. */
    cells(room) {
        const days = this.state.data.days;
        const out = [];
        for (let i = 0; i < days.length; i++) {
            const day = days[i];
            const booking = room.bookings.find((b) => b.arrival <= day && day < b.departure);
            if (!booking) {
                out.push({ key: room.id + day, free: true, day, span: 1 });
                continue;
            }
            let span = 1;
            while (i + span < days.length && days[i + span] < booking.departure) {
                span++;
            }
            out.push({
                key: room.id + day + booking.id,
                booking,
                span,
                startsBefore: booking.arrival < days[0],
                endsAfter: booking.departure > addDays(days[days.length - 1], 1),
            });
            i += span - 1;
        }
        return out;
    }

    bookingClass(b) {
        return [
            "o_rack_booking",
            `o_rack_${b.state}`,
            b.dnm ? "o_rack_dnm" : "",
            this.state.drag && this.state.drag.id === b.id ? "o_rack_dragging" : "",
        ].join(" ");
    }

    rowClass(room) {
        const over = this.state.over === room.id;
        if (!this.state.drag) {
            return room.blocked ? "o_rack_blocked" : "";
        }
        return [room.blocked ? "o_rack_blocked" : "", over ? (this.canTake(room) ? "o_rack_ok" : "o_rack_no") : ""].join(" ");
    }

    canTake(room) {
        const drag = this.state.drag;
        if (!drag || room.blocked || room.id === drag.fromRoom) {
            return false;
        }
        return !room.bookings.some((b) => b.id !== drag.id && b.arrival < drag.departure && drag.arrival < b.departure);
    }

    // ------------------------------------------------------------- navigation
    async shift(n) {
        this.state.dateFrom = addDays(this.state.dateFrom, n * this.state.days);
        await this.load();
    }
    async today() {
        this.state.dateFrom = this.state.data.today;
        await this.load();
    }
    async onDate(ev) {
        this.state.dateFrom = ev.target.value || this.state.data.today;
        await this.load();
    }
    async onBuilding(ev) {
        this.state.building = parseInt(ev.target.value) || false;
        await this.load();
    }
    async onDays(ev) {
        this.state.days = parseInt(ev.target.value) || 14;
        await this.load();
    }
    openBooking(b) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hms.reservation",
            res_id: b.id,
            views: [[false, "form"]],
        });
    }

    // ------------------------------------------------------------ drag & drop
    onDragStart(ev, booking, room) {
        if (!this.state.data.can_move) {
            ev.preventDefault();
            return;
        }
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", String(booking.id));
        this.state.drag = { ...booking, fromRoom: room ? room.id : false };
    }
    onDragEnd() {
        this.state.drag = null;
        this.state.over = null;
    }
    onDragOver(ev, room) {
        if (!this.state.drag) {
            return;
        }
        ev.preventDefault();
        this.state.over = room.id;
    }
    async onDrop(ev, room) {
        ev.preventDefault();
        const drag = this.state.drag;
        this.state.drag = null;
        this.state.over = null;
        if (!drag || room.id === drag.fromRoom) {
            return;
        }
        let reason = false;
        if ((drag.dnm && drag.fromRoom && !this.state.data.is_fom)) {
            reason = window.prompt(
                `${drag.name} is DO NOT MOVE. The Front Office Manager must approve the move.\nReason for the move:`
            );
            if (!reason) {
                return;
            }
        }
        await this.drop(drag, room, reason);
    }

    async drop(drag, room, reason) {
        this.state.busy = true;
        try {
            const result = await this.orm.call("hms.reservation", "hms_rack_drop", [
                drag.id,
                room.id,
                drag.fromRoom || false,
                reason || false,
            ]);
            this.notification.add(result.message, {
                type: result.status === "done" ? "success" : "warning",
            });
        } catch (error) {
            const message = error.data?.message || error.message;
            if (!reason && /needs the Front Office Manager/.test(message || "")) {
                const why = window.prompt(`${message}\n\nReason:`);
                if (why) {
                    this.state.busy = false;
                    return this.drop(drag, room, why);
                }
            } else {
                this.notification.add(message, { type: "danger", title: "Move refused" });
            }
        } finally {
            this.state.busy = false;
            await this.load();
        }
    }
}

registry.category("actions").add("cassandra_rack.room_rack", RoomRack);
