"""Words for what the Hub brings of its own: its rules and jobs, the data its events carry and the tools they call that no app
has put into words in its materials."""

from __future__ import annotations

#: The name a rule or a job of the Hub is kept with → how it reads in each language. It is kept as it was.
HUB_NAMES: dict[str, tuple[str, str]] = {
    "Backup when an app stops": ("Copia de seguridad al cerrar una app", "Backup when an app stops"),
    "New watched item → digest note": ("Lo nuevo de las páginas que sigo, al resumen", "News from the pages I follow, to the digest"),
    "Product alert → digest note": ("Los avisos de tienda, al resumen", "Shop alerts, to the digest"),
    "Shipment news → digest note": ("Los envíos, al resumen", "Parcels, to the digest"),
    "Repo problem → digest note": ("Los problemas de los repositorios, al resumen", "Repository problems, to the digest"),
    "Service down → try a restart": ("Volver a abrir una app caída", "Reopen an app that went down"),
    "Payment failed → notify": ("Avisarme de un pago fallido", "Tell me of a failed payment"),
    "Subscription price changed → notify": ("Avisarme si cambia una suscripción", "Tell me when a subscription changes price"),
    "New subscription → digest note": ("Las suscripciones nuevas, al resumen", "New subscriptions, to the digest"),
    "Home maintenance due → notify": ("Avisarme de los mantenimientos de casa", "Tell me of home maintenance"),
    "App incident → notify": ("Avisarme si una app falla", "Tell me when an app has problems"),
    "Minutes ready → people and deadlines": ("De cada acta, las personas y los plazos", "People and deadlines from every meeting"),
    "Commitment added → deadline": ("Los compromisos, a la agenda", "Commitments, to the calendar"),
    "Model published → benchmark run": ("Medir cada modelo que publico", "Measure every model I publish"),
    "Render done → post draft": ("Un borrador de publicación por cada vídeo", "A draft post for every video"),
    "Sales imported → income in the ledger": ("Las ventas, a las cuentas", "Sales, to the accounts"),
    "3D export done → model library": ("Las maquetas, a la biblioteca 3D", "Terrain models, to the 3D library"),
    "Audio downloaded → transcript library": ("Transcribir los audios que descargo", "Transcribe the audio I download"),
    "Compromiso con una persona → persona en el Cerebro": ("Recordar los compromisos con cada persona", "Remember commitments to each person"),
    "Envío → nota enlazada a la tienda": ("Recordar los envíos con su tienda", "Remember parcels with their shop"),
    "Plazo → nota con fecha": ("Recordar los plazos", "Remember deadlines"),
    "Documento archivado → nota enlazada al emisor": ("Recordar los papeles con quien los manda", "Remember papers with who sent them"),
    "Garantía → nota con fecha de fin": ("Recordar las garantías", "Remember warranties"),
    "Acta de reunión → nota enlazada a los asistentes": ("Recordar las reuniones con quien estuvo", "Remember meetings with who was there"),
    "Compra → nota enlazada a la tienda": ("Recordar las compras con su tienda", "Remember purchases with their shop"),
    "Tarea del Ágora terminada → nota enlazada a su espacio": ("Recordar las tareas terminadas del Ágora", "Remember finished Agora tasks"),
    "Nightly backup": ("Copia de seguridad cada noche", "Nightly backup"),
    "Prune old backups": ("Quitar las copias viejas", "Remove old backups"),
    "Rescan the 3D library": ("Repasar la biblioteca 3D", "Go through the 3D library"),
    "Scan the git repositories": ("Mirar los repositorios", "Check the repositories"),
    "Morning digest event": ("Aviso del resumen de la mañana", "Morning digest event"),
    "Resumen — Personal": ("Resumen de la mañana, personal", "Morning digest, personal"),
    "Resumen de la tarde — Personal": ("Resumen de la tarde, personal", "Afternoon digest, personal"),
    "Resumen — Trabajo": ("Resumen de la mañana, trabajo", "Morning digest, work"),
    "Resumen de la tarde — Trabajo": ("Resumen de la tarde, trabajo", "Afternoon digest, work"),
}
_BACK = {fold: kept for kept, both in HUB_NAMES.items() for fold in both}

#: The data events carry, by the last part of its path, with or without the «_id» that says it is which one.
DATA_WORDS: dict[str, tuple[str, str]] = {
    "title": ("título", "title"), "name": ("nombre", "name"), "summary": ("resumen", "summary"), "text": ("texto", "text"), "subject": ("asunto", "subject"), "from_domain": ("remitente", "sender"),
    "from": ("remitente", "sender"), "to_state": ("estado", "state"), "from_state": ("estado anterior", "earlier state"), "state": ("estado", "state"), "status": ("estado", "status"), "stage": ("estado", "stage"),
    "service_kind": ("servicio", "service"), "kind": ("clase", "kind"), "type": ("tipo", "type"), "media_kind": ("formato", "format"), "app": ("app", "app"), "price": ("precio", "price"),
    "old_price": ("precio anterior", "earlier price"), "amount": ("importe", "amount"), "merchant": ("comercio", "merchant"), "store": ("tienda", "shop"), "shop": ("tienda", "shop"), "product": ("producto", "product"),
    "url": ("enlace", "link"), "path": ("archivo", "file"), "file": ("archivo", "file"), "due": ("fecha", "date"), "due_on": ("fecha", "date"), "date": ("fecha", "date"), "when": ("fecha", "date"), "where": ("lugar", "place"),
    "carrier": ("transportista", "carrier"), "person": ("persona", "person"), "id": ("número", "number"), "uri": ("dirección", "address"), "source": ("app", "app"), "error": ("error", "error"), "repo": ("repositorio", "repository"),
    "mode": ("modo", "mode"), "project": ("proyecto", "project"), "message": ("mensaje", "message"), "count": ("cantidad", "how many"), "reason": ("motivo", "reason"), "today": ("fecha", "date"),
    "minutes": ("reunión", "meeting"), "doc": ("documento", "document"), "shipment": ("envío", "parcel"), "tracking_number": ("seguimiento", "tracking number"), "order_ref": ("pedido", "order"),
    "deadline": ("plazo", "deadline"), "delivered_at": ("entrega", "delivery"), "items": ("cosas", "things"), "attendees": ("asistentes", "people there"), "action_items": ("tareas", "tasks"), "task": ("tarea", "task"),
    "space": ("espacio", "space"), "until": ("fecha de fin", "end date"), "watch": ("búsqueda", "search"), "watcher_name": ("búsqueda", "search"), "label": ("nombre", "name"), "currency": ("moneda", "currency"),
    "probable_cause": ("causa", "cause"), "burst": ("serie", "series"), "ref": ("referencia", "reference"), "model": ("modelo", "model"), "batch": ("lote", "batch"), "job": ("trabajo", "job"), "dir": ("carpeta", "folder"),
    "agent": ("agente", "agent"), "commits": ("cambios", "commits"), "review_state": ("revisión", "review"),
}
#: What that data says when it is one of a few fixed words, read where a condition compares with the whole of it.
VALUE_WORDS: dict[str, tuple[str, str]] = {
    "app": ("una app", "an app"), "down": ("caída", "down"), "degraded": ("a medias", "degraded"), "up": ("en marcha", "running"), "healthy": ("en marcha", "running"), "running": ("en marcha", "running"),
    "publish": ("publicación", "publication"), "render": ("vídeo", "video"), "video": ("vídeo", "video"), "image": ("imagen", "picture"), "audio": ("audio", "audio"), "failed": ("fallido", "failed"),
    "delivered": ("entregado", "delivered"), "done": ("hecho", "done"), "open": ("abierto", "open"), "closed": ("cerrado", "closed"), "warning": ("aviso", "warning"), "critical": ("grave", "critical"),
    "invoice": ("factura", "invoice"), "receipt": ("ticket de compra", "receipt"), "bill": ("recibo", "bill"), "contract": ("contrato", "contract"), "insurance": ("seguro", "insurance"), "warranty": ("garantía", "warranty"),
    "tax": ("impuestos", "tax"), "official": ("notificación oficial", "official letter"), "fine": ("multa", "fine"), "payslip": ("nómina", "payslip"), "bank": ("extracto del banco", "bank statement"), "identity": ("documento de identidad", "identity document"),
    "manual": ("manual", "manual"),
}
#: Tools no app describes among its materials.
TOOL_WORDS: dict[str, tuple[str, str]] = {
    "people_from_minutes": ("Saca del acta quién estuvo y qué prometió", "Takes from the minutes who was there and what they promised"),
    "deadlines_from_minutes": ("Apunta los plazos del acta", "Notes the deadlines of the minutes"), "deadline_add": ("Apunta el plazo", "Notes the deadline"),
    "galton_run": ("Mide el modelo", "Measures the model"), "post_draft_from_media": ("Prepara un borrador de publicación", "Prepares a draft post"),
    "income_from_sales": ("Apunta los ingresos de las ventas", "Notes the income of the sales"), "models_rescan": ("Repasa la biblioteca 3D", "Goes through the 3D library"),
    "model_import_file": ("Guarda la pieza en la biblioteca", "Saves the model in the library"),
}


def named(name: object) -> object:
    """A name kept by the Hub in both languages; any other as it is."""
    said = HUB_NAMES.get(name) if isinstance(name, str) else None
    return {"es": said[0], "en": said[1]} if said else name


def kept_name(name: str, before: object) -> str:
    """The name to keep: the one it had when what is given is only how that one reads."""
    return str(before) if before and _BACK.get(name) == before else name


__all__ = ["DATA_WORDS", "HUB_NAMES", "TOOL_WORDS", "VALUE_WORDS", "kept_name", "named"]
