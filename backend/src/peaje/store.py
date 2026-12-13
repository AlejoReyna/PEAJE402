"""Persistencia en una sola tabla de DynamoDB (pk, sk).

Elementos:
  SITE#{site}            META                       datos del sitio y secretos cifrados
  SITE#{site}            STATS                      totales del panel (ADD atómico)
  SITE#{site}            UNLOCK#{cuenta}#{post}     artículo ya pagado: releer es gratis
  SITE#{site}            MOV#{ts}#{id}              movimiento (recarga, cobro o relectura)
  ACCT#{hash}            META                       cuenta de agente o lector (solo el hash de la llave)
  ACCT#{hash}            POCKET#{site}              bolsillo prepagado de esa cuenta en ese sitio
  ACCT#{hash}            DAY#{aaaa-mm-dd}           gasto del día (tope diario)
  ACCT#{hash}            ACTIVE_REQ#{site}          reserva atómica de la recarga activa (un solo push por cuenta+sitio)
  ACCT#{hash}            HELD#{site}#{req}          pago confirmado retenido por saldo máximo (obligación pendiente)
  SITE#{site}            REVIEW#{req}               solicitud que requiere revisión o conciliación (cola del editor)
  GRANT#{hash}           META                       pase revocable de alcance restringido (sitio/post/tope)
  REQ#{id}               META                       intención / solicitud de recarga (push CoDi)
  PEYTX#{tx}             META                       transactionId de pey -> solicitud; marca idempotente de abono
  PHONE#{celular}        HOUR#{aaaammddhh}          pushes por hora (antiabuso)
"""
from __future__ import annotations

import time
from typing import Any

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

_ser = TypeSerializer()
_des = TypeDeserializer()


def ser(item: dict[str, Any]) -> dict:
    return {k: _ser.serialize(v) for k, v in item.items() if v is not None}


def des(item: dict) -> dict[str, Any]:
    out = {k: _des.deserialize(v) for k, v in item.items()}
    # Decimal -> int para nuestros contadores (todo es entero en centavos)
    for k, v in out.items():
        if hasattr(v, "as_integer_ratio") and not isinstance(v, (int, float)):
            out[k] = int(v)
    return out


def mx_day(now: int | None = None) -> str:
    """Día calendario en CDMX (UTC-6, sin horario de verano)."""
    return time.strftime("%Y-%m-%d", time.gmtime((now or time.time()) - 6 * 3600))


def _activity_updates(table: str, site_id: str, day: str, post_id: str | None, *, title: str = "",
                      cents: int = 0, charges: int = 0, rereads: int = 0, topup_cents: int = 0,
                      topups: int = 0) -> list[dict]:
    """Contadores por artículo y por día (para top de artículos y comparación temporal del panel)."""
    out = [{"Update": {
        "TableName": table, "Key": ser({"pk": f"SITE#{site_id}", "sk": f"SDAY#{day}"}),
        "UpdateExpression": "ADD cents :c, charges :ch, rereads :rr, topup_cents :tc, topups :tp",
        "ExpressionAttributeValues": vals(c=cents, ch=charges, rr=rereads, tc=topup_cents, tp=topups)}}]
    if post_id:
        out.append({"Update": {
            "TableName": table, "Key": ser({"pk": f"SITE#{site_id}", "sk": f"ART#{post_id}"}),
            "UpdateExpression": "ADD cents :c, charges :ch, rereads :rr SET title = :t",
            "ExpressionAttributeValues": vals(c=cents, ch=charges, rr=rereads, t=(title or "")[:120])}})
    return out


def vals(**kwargs) -> dict:
    return {f":{k}": _ser.serialize(v) for k, v in kwargs.items()}


class ChargeResult:
    CHARGED = "charged"
    ALREADY = "already"
    INSUFFICIENT = "insufficient"
    DAILY_CAP = "daily_cap"


class CreditResult:
    CREDITED = "credited"
    DUPLICATE = "duplicate"
    BALANCE_CAP = "balance_cap"


class Store:
    def __init__(self, table_name: str, client=None):
        import boto3

        self.table = table_name
        self.db = client or boto3.client("dynamodb")

    # --- utilidades -------------------------------------------------------
    def _get(self, pk: str, sk: str, consistent: bool = True) -> dict | None:
        out = self.db.get_item(TableName=self.table, Key=ser({"pk": pk, "sk": sk}), ConsistentRead=consistent)
        return des(out["Item"]) if "Item" in out else None

    def _put(self, item: dict, condition: str | None = None) -> bool:
        kwargs: dict[str, Any] = {"TableName": self.table, "Item": ser(item)}
        if condition:
            kwargs["ConditionExpression"] = condition
        try:
            self.db.put_item(**kwargs)
            return True
        except self.db.exceptions.ConditionalCheckFailedException:
            return False

    # --- sitios -----------------------------------------------------------
    def put_site(self, site: dict) -> None:
        self._put({"pk": f"SITE#{site['site_id']}", "sk": "META", **site}, "attribute_not_exists(pk)")

    def update_site(self, site_id: str, fields: dict[str, Any]) -> None:
        names, values, sets = {}, {}, []
        for i, (k, v) in enumerate(fields.items()):
            names[f"#f{i}"] = k
            values[f":v{i}"] = _ser.serialize(v)
            sets.append(f"#f{i} = :v{i}")
        self.db.update_item(TableName=self.table, Key=ser({"pk": f"SITE#{site_id}", "sk": "META"}),
                            UpdateExpression="SET " + ", ".join(sets), ExpressionAttributeNames=names,
                            ExpressionAttributeValues=values, ConditionExpression="attribute_exists(pk)")

    def get_site(self, site_id: str) -> dict | None:
        return self._get(f"SITE#{site_id}", "META")

    # --- cuentas ----------------------------------------------------------
    def put_account(self, account: dict) -> None:
        self._put({"pk": f"ACCT#{account['account']}", "sk": "META", **account}, "attribute_not_exists(pk)")

    def get_account(self, account: str) -> dict | None:
        return self._get(f"ACCT#{account}", "META")

    def get_pocket(self, account: str, site_id: str) -> int:
        item = self._get(f"ACCT#{account}", f"POCKET#{site_id}")
        return int(item["balance"]) if item else 0

    def list_pockets(self, account: str) -> list[dict]:
        out = self.db.query(TableName=self.table, KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
                            ExpressionAttributeValues=vals(pk=f"ACCT#{account}", p="POCKET#"))
        return [des(i) for i in out.get("Items", [])]

    def get_day_spent(self, account: str, day: str) -> int:
        item = self._get(f"ACCT#{account}", f"DAY#{day}")
        return int(item["spent"]) if item else 0

    def is_unlocked(self, site_id: str, account: str, post_id: str) -> bool:
        return self._get(f"SITE#{site_id}", f"UNLOCK#{account}#{post_id}") is not None

    # --- pases revocables de alcance restringido --------------------------
    def put_grant(self, grant: dict) -> None:
        self._put({"pk": f"GRANT#{grant['grant_hash']}", "sk": "META", **grant}, "attribute_not_exists(pk)")
        self._put({"pk": f"ACCT#{grant['account']}", "sk": f"GRANTID#{grant['grant_id']}",
                   "grant_hash": grant["grant_hash"], "site_id": grant["site_id"],
                   "expires": grant["expires"], "ttl": grant["ttl"]}, "attribute_not_exists(pk)")

    def get_grant(self, grant_hash: str) -> dict | None:
        return self._get(f"GRANT#{grant_hash}", "META")

    def revoke_grant_by_id(self, account: str, grant_id: str) -> bool:
        ref = self._get(f"ACCT#{account}", f"GRANTID#{grant_id}")
        if not ref:
            return False
        now = int(time.time())
        try:
            self.db.update_item(
                TableName=self.table,
                Key=ser({"pk": f"GRANT#{ref['grant_hash']}", "sk": "META"}),
                UpdateExpression="SET revoked = :t, revoked_at = :now",
                ConditionExpression="attribute_exists(pk)",
                ExpressionAttributeValues=vals(t=True, now=now),
            )
            return True
        except self.db.exceptions.ConditionalCheckFailedException:
            return False

    # --- cobro atómico y relectura ----------------------------------------
    def record_reread(self, *, site_id: str, kind: str, post_id: str, movement_id: str, title: str = "") -> None:
        now = int(time.time())
        count_field = "agent_rereads" if kind == "agent" else "reader_rereads"
        self.db.transact_write_items(TransactItems=[
            {"Put": {"TableName": self.table, "Item": ser({
                "pk": f"SITE#{site_id}", "sk": f"MOV#{now:010d}#{movement_id}", "type": "reread", "kind": kind,
                "amount": 0, "post_id": post_id, "title": title[:120], "at": now})}},
            {"Update": {"TableName": self.table, "Key": ser({"pk": f"SITE#{site_id}", "sk": "STATS"}),
                        "UpdateExpression": f"ADD {count_field} :one",
                        "ExpressionAttributeValues": vals(one=1)}},
            *_activity_updates(self.table, site_id, mx_day(now), post_id, title=title, rereads=1),
        ])

    def charge(self, *, site_id: str, account: str, kind: str, post_id: str, price: int,
               daily_cap: int | None, day: str, movement_id: str, title: str = "") -> str:
        # 1. Relectura siempre es gratis, incluso con saldo $0 o tope diario agotado.
        if self.is_unlocked(site_id, account, post_id):
            return ChargeResult.ALREADY

        # 2. Validar tope diario antes de checar saldo (una denegación por tope no debe pedir recarga).
        if daily_cap is not None and price > daily_cap:
            return ChargeResult.DAILY_CAP

        now = int(time.time())
        items: list[dict] = [
            {"Put": {"TableName": self.table, "ConditionExpression": "attribute_not_exists(pk)",
                     "Item": ser({"pk": f"SITE#{site_id}", "sk": f"UNLOCK#{account}#{post_id}",
                                  "price": price, "at": now})}},
            {"Update": {"TableName": self.table, "Key": ser({"pk": f"ACCT#{account}", "sk": f"POCKET#{site_id}"}),
                        "UpdateExpression": "SET balance = balance - :p",
                        "ConditionExpression": "attribute_exists(balance) AND balance >= :p",
                        "ExpressionAttributeValues": vals(p=price)}},
        ]
        if daily_cap is not None:
            items.append({"Update": {
                "TableName": self.table, "Key": ser({"pk": f"ACCT#{account}", "sk": f"DAY#{day}"}),
                "UpdateExpression": "ADD spent :p SET #ttl = :ttl",
                "ConditionExpression": "attribute_not_exists(spent) OR spent <= :room",
                "ExpressionAttributeNames": {"#ttl": "ttl"},
                "ExpressionAttributeValues": vals(p=price, room=daily_cap - price, ttl=now + 3 * 86400)}})
        items.append({"Put": {"TableName": self.table, "Item": ser({
            "pk": f"SITE#{site_id}", "sk": f"MOV#{now:010d}#{movement_id}", "type": "charge", "kind": kind,
            "amount": price, "post_id": post_id, "title": title[:120], "at": now})}})
        stat_field = "agent_cents" if kind == "agent" else "reader_cents"
        count_field = "agent_charges" if kind == "agent" else "reader_charges"
        items.append({"Update": {
            "TableName": self.table, "Key": ser({"pk": f"SITE#{site_id}", "sk": "STATS"}),
            "UpdateExpression": f"ADD {stat_field} :p, {count_field} :one, pending_balance_cents :neg",
            "ExpressionAttributeValues": vals(p=price, one=1, neg=-price)}})
        items.extend(_activity_updates(self.table, site_id, day, post_id, title=title, cents=price, charges=1))
        try:
            self.db.transact_write_items(TransactItems=items)
            return ChargeResult.CHARGED
        except self.db.exceptions.TransactionCanceledException as exc:
            reasons = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            # Orden estricto: ALREADY > DAILY_CAP > INSUFFICIENT
            if reasons and reasons[0] == "ConditionalCheckFailed":
                return ChargeResult.ALREADY
            if daily_cap is not None and len(reasons) > 2 and reasons[2] == "ConditionalCheckFailed":
                return ChargeResult.DAILY_CAP
            if len(reasons) > 1 and reasons[1] == "ConditionalCheckFailed":
                return ChargeResult.INSUFFICIENT
            # Respaldo si el emulador no llena CancellationReasons
            if self.is_unlocked(site_id, account, post_id):
                return ChargeResult.ALREADY
            if daily_cap is not None and self.get_day_spent(account, day) + price > daily_cap:
                return ChargeResult.DAILY_CAP
            if self.get_pocket(account, site_id) < price:
                return ChargeResult.INSUFFICIENT
            raise

    # --- intenciones y solicitudes de recarga -----------------------------
    def reserve_intent(self, req: dict) -> bool:
        """Persiste la intención y reserva la recarga activa en UNA transacción condicional.

        Devuelve False si otra solicitud ya tiene la reserva de esa cuenta en ese sitio: solo el
        ganador llama a pey. No hay candados de Python; la exclusión la garantiza DynamoDB.
        """
        try:
            self.db.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.table, "ConditionExpression": "attribute_not_exists(pk)",
                         "Item": ser({"pk": f"REQ#{req['request_id']}", "sk": "META", **req})}},
                {"Put": {"TableName": self.table, "ConditionExpression": "attribute_not_exists(pk)",
                         "Item": ser({"pk": f"ACCT#{req['account']}", "sk": f"ACTIVE_REQ#{req['site_id']}",
                                      "request_id": req["request_id"], "expires": req["expires"],
                                      "ttl": req["ttl"]})}},
            ])
        except self.db.exceptions.TransactionCanceledException:
            return False
        self.note_stats(req["site_id"], last_request_status=req.get("status", "INITIATING"),
                        last_request_at=int(time.time()))
        return True

    def get_active_pointer(self, account: str, site_id: str) -> dict | None:
        return self._get(f"ACCT#{account}", f"ACTIVE_REQ#{site_id}")

    def get_active_request(self, account: str, site_id: str) -> dict | None:
        ptr = self._get(f"ACCT#{account}", f"ACTIVE_REQ#{site_id}")
        if not ptr:
            return None
        return self.get_request(ptr["request_id"])

    def clear_active_request(self, account: str, site_id: str, request_id: str) -> None:
        try:
            self.db.delete_item(
                TableName=self.table,
                Key=ser({"pk": f"ACCT#{account}", "sk": f"ACTIVE_REQ#{site_id}"}),
                ConditionExpression="request_id = :rid",
                ExpressionAttributeValues=vals(rid=request_id),
            )
        except self.db.exceptions.ConditionalCheckFailedException:
            pass

    def attach_transaction(self, request_id: str, transaction_id: str, *,
                           codi_id: str | None = None, new_status: str = "PENDING", ttl: int) -> bool:
        """Vincula transactionId de pey con la intención existente (idempotente)."""
        self._put({"pk": f"PEYTX#{transaction_id}", "sk": "META", "request_id": request_id, "ttl": ttl},
                  "attribute_not_exists(pk)")
        expr = "SET transaction_id = if_not_exists(transaction_id, :tx)"
        eav: dict[str, Any] = {"tx": transaction_id}
        ean: dict[str, str] = {}
        if codi_id:
            expr += ", codi_id = if_not_exists(codi_id, :cid)"
            eav["cid"] = codi_id
        if new_status:
            expr += ", #s = :ns"
            ean["#s"] = "status"
            eav["ns"] = new_status
        kwargs: dict[str, Any] = {
            "TableName": self.table,
            "Key": ser({"pk": f"REQ#{request_id}", "sk": "META"}),
            "UpdateExpression": expr,
            "ConditionExpression": "attribute_exists(pk) AND (#s = :init OR #s = :amb OR #s = :pend OR #s = :exp)",
            "ExpressionAttributeNames": {**ean, "#s": "status"},
            "ExpressionAttributeValues": vals(**eav, init="INITIATING", amb="AMBIGUOUS", pend="PENDING", exp="EXPIRED"),
        }
        try:
            out = self.db.update_item(**kwargs, ReturnValues="ALL_NEW")
        except self.db.exceptions.ConditionalCheckFailedException:
            return False
        site_id = des(out.get("Attributes", {})).get("site_id") if out.get("Attributes") else None
        if site_id and new_status:
            self.note_stats(site_id, last_request_status=new_status, last_request_at=int(time.time()))
        return True

    def get_request(self, request_id: str) -> dict | None:
        return self._get(f"REQ#{request_id}", "META")

    def request_for_transaction(self, transaction_id: str) -> dict | None:
        link = self._get(f"PEYTX#{transaction_id}", "META")
        return self.get_request(link["request_id"]) if link else None

    def set_request_status(self, request_id: str, status: str, expected: str | tuple[str, ...] = "PENDING",
                           extra: dict[str, Any] | None = None) -> bool:
        expected_list = (expected,) if isinstance(expected, str) else tuple(expected)
        cond_parts = []
        eav: dict[str, Any] = {"s": status}
        ean: dict[str, str] = {"#s": "status"}
        for idx, st in enumerate(expected_list):
            eav[f"e{idx}"] = st
            cond_parts.append(f"#s = :e{idx}")
        sets = ["#s = :s"]
        if extra:
            for idx, (k, v) in enumerate(extra.items()):
                if v is None:
                    continue
                ean[f"#x{idx}"] = k
                eav[f"x{idx}"] = v
                sets.append(f"#x{idx} = :x{idx}")
        try:
            out = self.db.update_item(
                TableName=self.table,
                Key=ser({"pk": f"REQ#{request_id}", "sk": "META"}),
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression=" OR ".join(cond_parts),
                ExpressionAttributeNames=ean,
                ExpressionAttributeValues=vals(**eav),
                ReturnValues="ALL_NEW",
            )
        except self.db.exceptions.ConditionalCheckFailedException:
            return False
        site_id = des(out.get("Attributes", {})).get("site_id") if out.get("Attributes") else None
        if site_id:
            self.note_stats(site_id, last_request_status=status, last_request_at=int(time.time()))
        return True

    def note_stats(self, site_id: str, **fields: Any) -> None:
        """Datos informativos del panel (no contables): último estado de recarga, último webhook verificado."""
        if not fields:
            return
        names = {f"#n{i}": k for i, k in enumerate(fields)}
        values = {f"v{i}": v for i, v in enumerate(fields.values())}
        self.db.update_item(
            TableName=self.table,
            Key=ser({"pk": f"SITE#{site_id}", "sk": "STATS"}),
            UpdateExpression="SET " + ", ".join(f"#n{i} = :v{i}" for i in range(len(fields))),
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=vals(**values),
        )

    def claim_reader_key(self, request_id: str) -> str | None:
        """Entrega la llave de lector una sola vez y la borra de la solicitud."""
        try:
            out = self.db.update_item(TableName=self.table, Key=ser({"pk": f"REQ#{request_id}", "sk": "META"}),
                                      UpdateExpression="REMOVE reader_key",
                                      ConditionExpression="attribute_exists(reader_key)", ReturnValues="ALL_OLD")
            return des(out["Attributes"]).get("reader_key")
        except self.db.exceptions.ConditionalCheckFailedException:
            return None

    def credit(self, req: dict, movement_id: str, *, transaction_id: str, paid_cents: int,
               source: str, tx_ref: str, tracking_ref: str = "", late: bool = False,
               max_balance: int | None = None) -> str:
        """Abona exactamente paid_cents al bolsillo. Idempotente por transactionId.

        Devuelve CreditResult.CREDITED | DUPLICATE | BALANCE_CAP.
        """
        now = int(time.time())
        # Garantizamos que exista el enlace PEYTX antes de la transacción de crédito.
        self._put({"pk": f"PEYTX#{transaction_id}", "sk": "META", "request_id": req["request_id"],
                   "ttl": req["ttl"]}, "attribute_not_exists(pk)")

        pocket_update: dict[str, Any] = {
            "TableName": self.table,
            "Key": ser({"pk": f"ACCT#{req['account']}", "sk": f"POCKET#{req['site_id']}"}),
            "UpdateExpression": "ADD balance :n SET site_id = :s",
            "ExpressionAttributeValues": vals(n=paid_cents, s=req["site_id"]),
        }
        if max_balance is not None:
            pocket_update["ConditionExpression"] = "attribute_not_exists(balance) OR balance <= :room"
            pocket_update["ExpressionAttributeValues"] = vals(
                n=paid_cents, s=req["site_id"], room=max_balance - paid_cents
            )

        mov_item = {
            "pk": f"SITE#{req['site_id']}",
            "sk": f"MOV#{now:010d}#{movement_id}",
            "type": "topup",
            "kind": req["kind"],
            "amount": paid_cents,
            "charged": paid_cents,
            "source": source,
            "ref": tx_ref,
            "late": late,
            "at": now,
        }
        if tracking_ref:
            mov_item["tracking_ref"] = tracking_ref

        try:
            self.db.transact_write_items(TransactItems=[
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"PEYTX#{transaction_id}", "sk": "META"}),
                            "UpdateExpression": "SET credited = :t, credited_cents = :n, #src = :src",
                            "ConditionExpression": (
                                "attribute_exists(pk) AND attribute_not_exists(credited) AND attribute_not_exists(held)"
                            ),
                            "ExpressionAttributeNames": {"#src": "source"},
                            "ExpressionAttributeValues": vals(t=now, n=paid_cents, src=source)}},
                {"Update": pocket_update},
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"REQ#{req['request_id']}", "sk": "META"}),
                            "UpdateExpression": (
                                "SET #s = :paid, paid_at = :t, transaction_id = :tx, "
                                "verified_cents = :n, verification_source = :src, late_reconciled = :late"
                            ),
                            "ConditionExpression": "#s <> :paid",
                            "ExpressionAttributeNames": {"#s": "status"},
                            "ExpressionAttributeValues": vals(
                                paid="PAID", t=now, tx=transaction_id, n=paid_cents, src=source, late=late
                            )}},
                {"Put": {"TableName": self.table, "Item": ser(mov_item)}},
                {"Delete": {"TableName": self.table,
                            "Key": ser({"pk": f"SITE#{req['site_id']}", "sk": f"REVIEW#{req['request_id']}"})}},
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"SITE#{req['site_id']}", "sk": "STATS"}),
                            "UpdateExpression": (
                                "ADD topup_cents :c, topups :one, pending_balance_cents :c "
                                "SET last_payment_at = :t, last_payment_ref = :ref, last_payment_source = :src, "
                                "last_request_status = :lrs, last_request_at = :t"
                            ),
                            "ExpressionAttributeValues": vals(c=paid_cents, one=1, t=now, ref=tx_ref, src=source,
                                                              lrs="PAID")}},
                *_activity_updates(self.table, req["site_id"], mx_day(now), None, topup_cents=paid_cents, topups=1),
            ])
            self.clear_active_request(req["account"], req["site_id"], req["request_id"])
            return CreditResult.CREDITED
        except self.db.exceptions.TransactionCanceledException as exc:
            reasons = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            if len(reasons) > 1 and reasons[1] == "ConditionalCheckFailed" and reasons[0] != "ConditionalCheckFailed":
                return CreditResult.BALANCE_CAP
            return CreditResult.DUPLICATE

    # --- pagos confirmados retenidos por saldo máximo ---------------------
    def hold_payment(self, req: dict, movement_id: str, *, transaction_id: str, paid_cents: int, source: str,
                     tx_ref: str, tracking_ref: str = "", late: bool = False) -> bool:
        """Registra un pago verificado que no cabe en el saldo máximo como obligación pendiente.

        El dinero queda trazable: solicitud PAID_HELD, movimiento "held", contador en STATS,
        entrada en la cola de revisión y un apuntador por cuenta para liberarlo después.
        """
        now = int(time.time())
        held_item = {"pk": f"ACCT#{req['account']}", "sk": f"HELD#{req['site_id']}#{req['request_id']}",
                     "request_id": req["request_id"], "site_id": req["site_id"], "transaction_id": transaction_id,
                     "amount": paid_cents, "source": source, "tx_ref": tx_ref, "at": now}
        mov_item = {"pk": f"SITE#{req['site_id']}", "sk": f"MOV#{now:010d}#{movement_id}", "type": "held",
                    "kind": req["kind"], "amount": paid_cents, "source": source, "ref": tx_ref, "late": late,
                    "at": now}
        if tracking_ref:
            mov_item["tracking_ref"] = tracking_ref
        try:
            self.db.transact_write_items(TransactItems=[
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"PEYTX#{transaction_id}", "sk": "META"}),
                            "UpdateExpression": "SET held = :t, held_cents = :n",
                            "ConditionExpression": (
                                "attribute_exists(pk) AND attribute_not_exists(credited) AND attribute_not_exists(held)"
                            ),
                            "ExpressionAttributeValues": vals(t=now, n=paid_cents)}},
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"REQ#{req['request_id']}", "sk": "META"}),
                            "UpdateExpression": (
                                "SET #s = :held, held_at = :t, transaction_id = :tx, verified_cents = :n, "
                                "verification_source = :src, review_reason = :rr, late_reconciled = :late"
                            ),
                            "ConditionExpression": "#s <> :paid AND #s <> :held",
                            "ExpressionAttributeNames": {"#s": "status"},
                            "ExpressionAttributeValues": vals(held="PAID_HELD", paid="PAID", t=now, tx=transaction_id,
                                                              n=paid_cents, src=source, rr="balance_cap_exceeded",
                                                              late=late)}},
                {"Put": {"TableName": self.table, "Item": ser(held_item)}},
                {"Put": {"TableName": self.table, "Item": ser(mov_item)}},
                {"Put": {"TableName": self.table, "Item": ser({
                    "pk": f"SITE#{req['site_id']}", "sk": f"REVIEW#{req['request_id']}",
                    "request_id": req["request_id"], "status": "PAID_HELD", "reason": "balance_cap_exceeded",
                    "amount": paid_cents, "kind": req["kind"], "at": now})}},
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"SITE#{req['site_id']}", "sk": "STATS"}),
                            "UpdateExpression": ("ADD held_cents :c, held_count :one "
                                                 "SET last_request_status = :lrs, last_request_at = :t"),
                            "ExpressionAttributeValues": vals(c=paid_cents, one=1, lrs="PAID_HELD", t=now)}},
                # Dinero CoDi recibido ese día (aunque quede retenido); al liberarse no se vuelve a contar.
                *_activity_updates(self.table, req["site_id"], mx_day(now), None, topup_cents=paid_cents, topups=1),
            ])
        except self.db.exceptions.TransactionCanceledException:
            return False
        self.clear_active_request(req["account"], req["site_id"], req["request_id"])
        return True

    def held_for(self, account: str, site_id: str) -> list[dict]:
        out = self.db.query(TableName=self.table, KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
                            ExpressionAttributeValues=vals(pk=f"ACCT#{account}", p=f"HELD#{site_id}#"))
        return [des(i) for i in out.get("Items", [])]

    def release_held(self, account: str, held: dict, movement_id: str, max_balance: int | None) -> bool:
        """Abona un pago retenido cuando ya cabe en el saldo máximo. Idempotente."""
        now = int(time.time())
        amount = int(held["amount"])
        site_id = held["site_id"]
        pocket_update: dict[str, Any] = {
            "TableName": self.table, "Key": ser({"pk": f"ACCT#{account}", "sk": f"POCKET#{site_id}"}),
            "UpdateExpression": "ADD balance :n SET site_id = :s",
            "ExpressionAttributeValues": vals(n=amount, s=site_id),
        }
        if max_balance is not None:
            pocket_update["ConditionExpression"] = "attribute_not_exists(balance) OR balance <= :room"
            pocket_update["ExpressionAttributeValues"] = vals(n=amount, s=site_id, room=max_balance - amount)
        try:
            self.db.transact_write_items(TransactItems=[
                {"Delete": {"TableName": self.table, "Key": ser({"pk": held["pk"], "sk": held["sk"]}),
                            "ConditionExpression": "attribute_exists(pk)"}},
                {"Update": {"TableName": self.table,
                            "Key": ser({"pk": f"PEYTX#{held['transaction_id']}", "sk": "META"}),
                            "UpdateExpression": "SET credited = :t, credited_cents = :n REMOVE held",
                            "ConditionExpression": "attribute_exists(held) AND attribute_not_exists(credited)",
                            "ExpressionAttributeValues": vals(t=now, n=amount)}},
                {"Update": pocket_update},
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"REQ#{held['request_id']}", "sk": "META"}),
                            "UpdateExpression": "SET #s = :paid, paid_at = :t",
                            "ConditionExpression": "#s = :held",
                            "ExpressionAttributeNames": {"#s": "status"},
                            "ExpressionAttributeValues": vals(paid="PAID", held="PAID_HELD", t=now)}},
                {"Put": {"TableName": self.table, "Item": ser({
                    "pk": f"SITE#{site_id}", "sk": f"MOV#{now:010d}#{movement_id}", "type": "topup",
                    "kind": "agent", "amount": amount, "charged": amount, "source": "held_release",
                    "ref": held.get("tx_ref", ""), "late": True, "at": now})}},
                {"Delete": {"TableName": self.table, "Key": ser({"pk": f"SITE#{site_id}", "sk": f"REVIEW#{held['request_id']}"})}},
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"SITE#{site_id}", "sk": "STATS"}),
                            "UpdateExpression": (
                                "ADD topup_cents :c, topups :one, pending_balance_cents :c, held_cents :neg, "
                                "held_count :mone SET last_payment_at = :t, last_payment_ref = :ref, "
                                "last_payment_source = :src"
                            ),
                            "ExpressionAttributeValues": vals(c=amount, one=1, neg=-amount, mone=-1, t=now,
                                                              ref=held.get("tx_ref", ""), src="held_release")}},
            ])
            return True
        except self.db.exceptions.TransactionCanceledException:
            return False

    # --- cola de revisión del editor --------------------------------------
    def put_review(self, site_id: str, request_id: str, **fields: Any) -> None:
        self._put({"pk": f"SITE#{site_id}", "sk": f"REVIEW#{request_id}", "request_id": request_id,
                   "at": int(time.time()), **fields})

    def delete_review(self, site_id: str, request_id: str) -> None:
        self.db.delete_item(TableName=self.table, Key=ser({"pk": f"SITE#{site_id}", "sk": f"REVIEW#{request_id}"}))

    def list_review(self, site_id: str, limit: int = 50) -> list[dict]:
        out = self.db.query(TableName=self.table, KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
                            ExpressionAttributeValues=vals(pk=f"SITE#{site_id}", p="REVIEW#"), Limit=limit)
        return [des(i) for i in out.get("Items", [])]

    # --- antiabuso --------------------------------------------------------
    def take_push_slot(self, phone: str, hour: str, limit: int) -> bool:
        try:
            self.db.update_item(TableName=self.table, Key=ser({"pk": f"PHONE#{phone}", "sk": f"HOUR#{hour}"}),
                                UpdateExpression="ADD pushes :one SET #ttl = :ttl",
                                ConditionExpression="attribute_not_exists(pushes) OR pushes < :limit",
                                ExpressionAttributeNames={"#ttl": "ttl"},
                                ExpressionAttributeValues=vals(one=1, limit=limit, ttl=int(time.time()) + 7200))
            return True
        except self.db.exceptions.ConditionalCheckFailedException:
            return False

    # --- panel ------------------------------------------------------------
    def stats(self, site_id: str) -> dict:
        return self._get(f"SITE#{site_id}", "STATS", consistent=True) or {}

    def top_articles(self, site_id: str, limit: int = 5) -> list[dict]:
        out = self.db.query(TableName=self.table, KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
                            ExpressionAttributeValues=vals(pk=f"SITE#{site_id}", p="ART#"))
        rows = [des(i) for i in out.get("Items", [])]
        rows.sort(key=lambda r: (-int(r.get("cents", 0)), -int(r.get("charges", 0)), -int(r.get("rereads", 0))))
        return rows[:limit]

    def daily(self, site_id: str, since_day: str) -> list[dict]:
        out = self.db.query(TableName=self.table, KeyConditionExpression="pk = :pk AND sk BETWEEN :a AND :b",
                            ExpressionAttributeValues=vals(pk=f"SITE#{site_id}", a=f"SDAY#{since_day}",
                                                           b="SDAY#9999"))
        return [des(i) for i in out.get("Items", [])]

    def recent_movements(self, site_id: str, limit: int = 20) -> list[dict]:
        out = self.db.query(TableName=self.table, KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
                            ExpressionAttributeValues=vals(pk=f"SITE#{site_id}", p="MOV#"),
                            ScanIndexForward=False, Limit=limit)
        return [des(i) for i in out.get("Items", [])]
