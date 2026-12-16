/* eslint-disable @typescript-eslint/no-explicit-any */
// Delivery addresses: list, add (from our GST registration or a site with no GSTIN), switch off / on.
import { MapPin, Plus } from "lucide-react";
import { useState } from "react";

import { Badge, Btn, Empty, Field, Modal, Note, Page, Segmented, State, Table, act, useDialog, useLoad } from "../../admin/kit";
import { api, ApiError } from "../../lib/api";
import { useBuyer } from "../BuyerShell";

export default function Addresses() {
  const a = useLoad<{ rows: any[]; states: string[]; can_manage: boolean }>("/api/v1/buyer/addresses");
  const [adding, setAdding] = useState(false);
  const dlg = useDialog();
  return (
    <Page title="Delivery addresses" actions={a.data?.can_manage && <Btn tone="primary" icon={Plus} onClick={() => setAdding(true)}>Add address</Btn>}>
      <Note>Stockists see the delivery address on every enquiry and deal. Switching an address off removes it from "Deliver to"; past enquiries and orders keep it.</Note>
      <State loading={a.loading && !a.data} error={a.error}>
        {a.data?.rows.length ? (
          <Table rows={a.data.rows} empty="No addresses" cols={[
            { key: "n", label: "Name", render: (r) => <><b>{r.name}</b><small>{r.address}</small></> },
            { key: "c", label: "City", render: (r) => <>{r.city}<small>{r.state}</small></> },
            { key: "k", label: "Type", render: (r) => r.kind === "gst" ? <>From GST<small className="mono">{r.gstin}</small></> : "Site (no GSTIN)" },
            { key: "s", label: "Status", render: (r) => <Badge v={r.status} /> },
            { key: "a", label: "", render: (r) => a.data!.can_manage && (r.status === "active"
              ? <Btn size="xs" tone="ghost" onClick={async () => {
                if (await dlg.confirm(`Switch off ${r.name}`, "It won't appear in Deliver to any more. Past enquiries and orders keep it.", { confirm: "Switch off" })
                  && await act("POST", `/api/v1/buyer/addresses/${r.id}/deactivate`, undefined, `${r.name} switched off.`)) void a.reload();
              }}>Switch off</Btn>
              : <Btn size="xs" onClick={async () => { if (await act("POST", `/api/v1/buyer/addresses/${r.id}/activate`, undefined, `${r.name} is active again.`)) void a.reload(); }}>Switch on</Btn>) },
          ]} />
        ) : <Empty icon={MapPin} title="No delivery addresses yet" text="Add your site or yard so stockists know where to deliver."
          action={a.data?.can_manage ? <Btn tone="primary" onClick={() => setAdding(true)}>Add address</Btn> : undefined} />}
      </State>
      {adding && <AddAddress onClose={() => setAdding(false)} onAdded={() => { setAdding(false); void a.reload(); }} />}
      {dlg.node}
    </Page>
  );
}

/** Add a delivery address. Used on the Delivery addresses page and from every "Deliver to" list. */
export function AddAddress({ onClose, onAdded }: { onClose: () => void; onAdded: (a: { id: string; name: string }) => void }) {
  const meta = useLoad<{ states: string[]; can_manage: boolean }>("/api/v1/buyer/addresses");
  const [kind, setKind] = useState<"site" | "gst">("site");
  const [f, setF] = useState({ name: "", address: "", city: "", state: "", pin: "", gstin: "" });
  const [places, setPlaces] = useState<string[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  const ok = f.name.trim().length >= 2 && f.address.trim().length >= 5 && f.city.trim().length >= 2
    && (kind === "site" ? !!f.state && /^[1-9]\d{5}$/.test(f.pin) : !!places);
  if (meta.data && !meta.data.can_manage) {
    return <Modal open title="Add a delivery address" onClose={onClose}><Note>Ask your Buyer owner to add delivery addresses.</Note></Modal>;
  }
  return (
    <Modal open title="Add a delivery address" onClose={onClose}>
      <Segmented label="Address type" value={kind} onChange={(v) => { setKind(v); setErr(null); }}
        options={[["site", "Site or yard"], ["gst", "From our GST registration"]]} />
      {err && <Note tone="bad">{err}</Note>}
      {kind === "gst" && (
        <Field label="GSTIN (registered to your company's PAN)" hint="Use this for another of your registered places, in any state.">
          <span style={{ display: "flex", gap: 8 }}>
            <input className="ainput mono" maxLength={15} value={f.gstin} onChange={(e) => { set("gstin", e.target.value.toUpperCase()); setPlaces(null); }} />
            <span style={{ whiteSpace: "nowrap" }}><Btn disabled={f.gstin.length !== 15 || busy} onClick={async () => {
              setErr(null); setBusy(true);
              try {
                const r = await api<{ places: string[]; state: string }>("POST", "/api/v1/buyer/addresses/lookup", { gstin: f.gstin });
                setPlaces(r.places); setF((x) => ({ ...x, state: r.state, address: r.places[0] ?? "" }));
              } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); }
            }}>Fetch places</Btn></span>
          </span>
        </Field>
      )}
      {kind === "gst" && places && (
        <Field label="Registered place"><select className="aselect" value={f.address} onChange={(e) => set("address", e.target.value)}>
          {places.map((p) => <option key={p}>{p}</option>)}</select></Field>
      )}
      <div className="grid2">
        <Field label="Name" hint="What your team calls it, e.g. Bopal tower site"><input className="ainput" maxLength={120} value={f.name} onChange={(e) => set("name", e.target.value)} autoFocus /></Field>
        <Field label="City"><input className="ainput" maxLength={80} value={f.city} onChange={(e) => set("city", e.target.value)} /></Field>
      </div>
      {kind === "site" && <>
        <Field label="Address"><textarea className="atext" rows={2} maxLength={500} value={f.address} onChange={(e) => set("address", e.target.value)}
          placeholder="Plot / survey no., area, landmark" /></Field>
        <div className="grid2">
          <Field label="State"><select className="aselect" value={f.state} onChange={(e) => set("state", e.target.value)}>
            <option value="">Choose</option>{meta.data?.states.map((s) => <option key={s}>{s}</option>)}</select></Field>
          <Field label="PIN code"><input className="ainput" inputMode="numeric" maxLength={6} value={f.pin} onChange={(e) => set("pin", e.target.value.replace(/\D/g, ""))} /></Field>
        </div>
      </>}
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={onClose}>Cancel</button>
        <Btn tone="primary" disabled={!ok || busy} onClick={async () => {
          setErr(null); setBusy(true);
          try {
            const r = await api<{ id: string; name: string }>("POST", "/api/v1/buyer/addresses", { kind, ...f, gstin: kind === "gst" ? f.gstin : null });
            onAdded(r);
          } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); }
        }}>Add address</Btn>
      </div>
    </Modal>
  );
}

/** "Deliver to" select with "+ Add new address" at the end of the list. */
export function DeliverTo({ addresses, value, onChange, onAdded, label = "Deliver to" }: {
  addresses: { id: string; name: string; city: string }[]; value: string; onChange: (v: string) => void; onAdded: () => void; label?: string;
}) {
  const { ctx } = useBuyer();
  const [adding, setAdding] = useState(false);
  return (
    <>
      <Field label={label} hint={addresses.length ? undefined : ctx?.can.addresses ? "No addresses yet: add one." : "Ask your Buyer owner to add a delivery address."}>
        <select className="aselect" value={value} onChange={(e) => (e.target.value === "__new" ? setAdding(true) : onChange(e.target.value))}>
          <option value="">{addresses.length ? "Choose a delivery address" : "No delivery addresses yet"}</option>
          {addresses.map((a) => <option key={a.id} value={a.id}>{a.name}, {a.city}</option>)}
          {ctx?.can.addresses && <option value="__new">+ Add new address…</option>}
        </select>
      </Field>
      {adding && <AddAddress onClose={() => setAdding(false)} onAdded={(a) => { setAdding(false); onAdded(); onChange(a.id); }} />}
    </>
  );
}
