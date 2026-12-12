"""Persistencia en una sola tabla de DynamoDB (pk, sk).

Elementos:
  SITE#{site}            META                       datos del sitio y secretos cifrados
  SITE#{site}            STATS                      totales del panel (ADD atómico)
  SITE#{site}            UNLOCK#{cuenta}#{post}     artículo ya pagado: releer es gratis
  SITE#{site}            MOV#{ts}#{id}              movimiento (cobro o recarga)
  ACCT#{hash}            META                       cuenta de agente o lector (solo el hash de la llave)
  ACCT#{hash}            POCKET#{site}              bolsillo prepagado de esa cuenta en ese sitio
  ACCT#{hash}            DAY#{aaaa-mm-dd}           gasto del día (tope diario)
  REQ#{id}               META                       solicitud de recarga (push CoDi)
  PEYTX#{tx}             META                       transactionId de pey → solicitud; marca de abono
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
    # Decimal -> int para nuestros contadores (todo es entero)
    for k, v in out.items():
        if hasattr(v, "as_integer_ratio") and not isinstance(v, (int, float)):
            out[k] = int(v)
    return out


def vals(**kwargs) -> dict:
    return {f":{k}": _ser.serialize(v) for k, v in kwargs.items()}


class ChargeResult:
    CHARGED = "charged"
    ALREADY = "already"
    INSUFFICIENT = "insufficient"
    DAILY_CAP = "daily_cap"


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

    # --- cobro atómico ----------------------------------------------------
    def charge(self, *, site_id: str, account: str, kind: str, post_id: str, price: int,
               daily_cap: int | None, day: str, movement_id: str, title: str = "") -> str:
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
            "UpdateExpression": f"ADD {stat_field} :p, {count_field} :one",
            "ExpressionAttributeValues": vals(p=price, one=1)}})
        if daily_cap is not None and price > daily_cap:
            return ChargeResult.DAILY_CAP
        try:
            self.db.transact_write_items(TransactItems=items)
            return ChargeResult.CHARGED
        except self.db.exceptions.TransactionCanceledException as exc:
            reasons = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            if reasons and reasons[0] == "ConditionalCheckFailed":
                return ChargeResult.ALREADY
            if len(reasons) > 1 and reasons[1] == "ConditionalCheckFailed":
                return ChargeResult.INSUFFICIENT
            if daily_cap is not None and len(reasons) > 2 and reasons[2] == "ConditionalCheckFailed":
                return ChargeResult.DAILY_CAP
            # Sin razones (algunos emuladores): revisamos a mano en el mismo orden.
            if self.is_unlocked(site_id, account, post_id):
                return ChargeResult.ALREADY
            if self.get_pocket(account, site_id) < price:
                return ChargeResult.INSUFFICIENT
            if daily_cap is not None and self.get_day_spent(account, day) + price > daily_cap:
                return ChargeResult.DAILY_CAP
            raise

    # --- solicitudes de recarga ------------------------------------------
    def put_request(self, req: dict) -> None:
        self._put({"pk": f"REQ#{req['request_id']}", "sk": "META", **req}, "attribute_not_exists(pk)")
        self._put({"pk": f"PEYTX#{req['transaction_id']}", "sk": "META", "request_id": req["request_id"],
                   "ttl": req["ttl"]}, "attribute_not_exists(pk)")

    def get_request(self, request_id: str) -> dict | None:
        return self._get(f"REQ#{request_id}", "META")

    def request_for_transaction(self, transaction_id: str) -> dict | None:
        link = self._get(f"PEYTX#{transaction_id}", "META")
        return self.get_request(link["request_id"]) if link else None

    def set_request_status(self, request_id: str, status: str, expected: str = "PENDING") -> bool:
        try:
            self.db.update_item(TableName=self.table, Key=ser({"pk": f"REQ#{request_id}", "sk": "META"}),
                                UpdateExpression="SET #s = :s", ConditionExpression="#s = :e",
                                ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues=vals(s=status, e=expected))
            return True
        except self.db.exceptions.ConditionalCheckFailedException:
            return False

    def claim_reader_key(self, request_id: str) -> str | None:
        """Entrega la llave de lector una sola vez y la borra de la solicitud."""
        try:
            out = self.db.update_item(TableName=self.table, Key=ser({"pk": f"REQ#{request_id}", "sk": "META"}),
                                      UpdateExpression="REMOVE reader_key",
                                      ConditionExpression="attribute_exists(reader_key)", ReturnValues="ALL_OLD")
            return des(out["Attributes"]).get("reader_key")
        except self.db.exceptions.ConditionalCheckFailedException:
            return None

    def credit(self, req: dict, movement_id: str) -> bool:
        """Abona el monto nominal al bolsillo. Idempotente por transactionId. True si abonó ahora."""
        now = int(time.time())
        try:
            self.db.transact_write_items(TransactItems=[
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"PEYTX#{req['transaction_id']}", "sk": "META"}),
                            "UpdateExpression": "SET credited = :t",
                            "ConditionExpression": "attribute_exists(pk) AND attribute_not_exists(credited)",
                            "ExpressionAttributeValues": vals(t=now)}},
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"ACCT#{req['account']}", "sk": f"POCKET#{req['site_id']}"}),
                            "UpdateExpression": "ADD balance :n SET site_id = :s",
                            "ExpressionAttributeValues": vals(n=req["amount_nominal"], s=req["site_id"])}},
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"REQ#{req['request_id']}", "sk": "META"}),
                            "UpdateExpression": "SET #s = :paid, paid_at = :t",
                            "ExpressionAttributeNames": {"#s": "status"},
                            "ExpressionAttributeValues": vals(paid="PAID", t=now)}},
                {"Put": {"TableName": self.table, "Item": ser({
                    "pk": f"SITE#{req['site_id']}", "sk": f"MOV#{now:010d}#{movement_id}", "type": "topup",
                    "kind": req["kind"], "amount": req["amount_nominal"], "charged": req["amount_charged"], "at": now})}},
                {"Update": {"TableName": self.table, "Key": ser({"pk": f"SITE#{req['site_id']}", "sk": "STATS"}),
                            "UpdateExpression": "ADD topup_cents :c, topups :one",
                            "ExpressionAttributeValues": vals(c=req["amount_charged"], one=1)}},
            ])
            return True
        except self.db.exceptions.TransactionCanceledException:
            return False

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
        return self._get(f"SITE#{site_id}", "STATS", consistent=False) or {}

    def recent_movements(self, site_id: str, limit: int = 10) -> list[dict]:
        out = self.db.query(TableName=self.table, KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
                            ExpressionAttributeValues=vals(pk=f"SITE#{site_id}", p="MOV#"),
                            ScanIndexForward=False, Limit=limit)
        return [des(i) for i in out.get("Items", [])]
