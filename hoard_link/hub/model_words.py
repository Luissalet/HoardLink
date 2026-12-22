"""The names of the functions that ask the model, as a person reads them.

An app may say its own (``x-family.model_tasks`` of its manifest). The rest are short names in English, ``outline-generate`` or
``chapter-summary``: a thing and what is done with it, or a thing of a thing. That much can be put in Spanish without a model; a name with a
word that is not here is shown as it is."""

from __future__ import annotations

import re

#: Names that say little on their own.
WHOLE = {
    "": ("Sin decir para qué", "Without saying what for"), "link-chat": ("Sin decir para qué", "Without saying what for"), "chat": ("Conversación", "Conversation"),
    "agent": ("Trabajo de un agente", "Work of an agent"), "night-piece": ("Turno de noche", "Night shift"), "night-choice": ("Elegir qué hacer de noche", "Choosing the night's work"),
    "vision": ("Mirar imágenes", "Looking at pictures"), "agora-threads": ("Títulos del Ágora", "Agora titles"), "agora-review": ("Revisión del Ágora", "Agora review"),
    "agora-router": ("Repartir en el Ágora", "Agora routing"), "fix-memory": ("Memoria de arreglos", "Fix memory"), "bg-monitor": ("Vigilancia de fondo", "Background watch"),
    "task-scheduler": ("Tareas programadas", "Scheduled tasks"), "instincts": ("Aprender de lo que haces", "Learning from what you do"), "extract": ("Sacar datos", "Extracting"),
    "miniapps": ("Hacer miniapps", "Making mini apps"),
}
DO = {
    "generate": "generar", "create": "crear", "make": "hacer", "write": "escribir", "rewrite": "reescribir", "draft": "redactar", "edit": "editar", "fix": "corregir", "repair": "arreglar",
    "check": "comprobar", "verify": "verificar", "review": "revisar", "read": "leer", "reread": "releer", "summarize": "resumir", "summarise": "resumir", "translate": "traducir",
    "classify": "clasificar", "triage": "clasificar", "sort": "ordenar", "tag": "etiquetar", "label": "etiquetar", "name": "poner nombre a", "rename": "cambiar el nombre a", "extract": "sacar",
    "find": "buscar", "search": "buscar", "ask": "preguntar por", "answer": "responder", "explain": "explicar", "describe": "describir", "compare": "comparar", "match": "emparejar",
    "suggest": "proponer", "propose": "proponer", "plan": "planear", "design": "diseñar", "improve": "mejorar", "polish": "pulir", "expand": "ampliar", "shorten": "acortar", "split": "partir",
    "merge": "juntar", "index": "indexar", "analyze": "analizar", "analyse": "analizar", "score": "puntuar", "rank": "ordenar", "judge": "juzgar", "import": "importar", "transcribe": "transcribir",
    "prepare": "preparar", "complete": "completar", "continue": "continuar", "update": "actualizar", "choose": "elegir", "clean": "limpiar", "cast": "repartir", "rehearse": "ensayar",
}
THING = {
    "chapter": "capítulo", "chapters": "capítulos", "scene": "escena", "scenes": "escenas", "character": "personaje", "characters": "personajes", "book": "libro", "books": "libros", "story": "historia",
    "outline": "esquema", "slide": "diapositiva", "slides": "diapositivas", "deck": "presentación", "note": "nota", "notes": "notas", "page": "página", "pages": "páginas", "text": "texto",
    "document": "documento", "documents": "documentos", "paper": "papel", "papers": "papeles", "form": "formulario", "summary": "resumen", "summaries": "resúmenes", "title": "título", "titles": "títulos",
    "mail": "correo", "email": "correo", "message": "mensaje", "messages": "mensajes", "reply": "respuesta", "letter": "carta", "cover": "portada", "offer": "oferta", "offers": "ofertas",
    "price": "precio", "prices": "precios", "purchase": "compra", "purchases": "compras", "receipt": "ticket", "invoice": "factura", "recipe": "receta", "recipes": "recetas", "meal": "comida",
    "image": "imagen", "images": "imágenes", "picture": "imagen", "photo": "foto", "photos": "fotos", "video": "vídeo", "audio": "audio", "voice": "voz", "song": "canción", "sound": "sonido",
    "model": "modelo", "part": "pieza", "parts": "piezas", "piece": "pieza", "sprite": "sprite", "sprites": "sprites", "game": "juego", "games": "juegos", "card": "tarjeta", "cards": "tarjetas",
    "question": "pregunta", "questions": "preguntas", "answers": "respuestas", "quiz": "examen", "lesson": "lección", "course": "curso", "source": "fuente", "sources": "fuentes", "link": "enlace",
    "links": "enlaces", "web": "web", "news": "noticias", "report": "informe", "table": "tabla", "data": "datos", "chart": "gráfico", "code": "código", "test": "prueba", "tests": "pruebas",
    "memory": "memoria", "index": "índice", "tags": "etiquetas", "name": "nombre", "names": "nombres", "person": "persona", "people": "personas", "job": "trabajo", "event": "acto", "date": "fecha",
    "dates": "fechas", "plan": "plan", "task": "tarea", "tasks": "tareas", "ocr": "OCR", "pdf": "PDF", "beta": "beta", "reader": "lector", "review": "revisión", "research": "investigación",
    "answer": "respuesta", "prompt": "instrucción", "style": "estilo", "prose": "prosa", "translation": "traducción", "description": "descripción", "blurb": "reseña", "expense": "gasto", "expenses": "gastos",
}


def spanish(task: str) -> str:
    """The name in Spanish, or an empty string when some word of it is not known."""
    parts = [p for p in re.split(r"[-_.\s]+", task.lower()) if p]
    if not parts or len(parts) > 4:
        return ""
    if len(parts) == 1:
        text = THING.get(parts[0]) or DO.get(parts[0], "")
    elif parts[-1] in DO and parts[-1] not in ("review", "answer", "plan", "index", "name") and all(p in THING for p in parts[:-1]):
        text = f"{DO[parts[-1]]} {' de '.join(THING[p] for p in reversed(parts[:-1]))}"            # outline-generate
    elif parts[0] in DO and all(p in THING for p in parts[1:]):
        text = f"{DO[parts[0]]} {' de '.join(THING[p] for p in reversed(parts[1:]))}"              # translate-chapter
    elif all(p in THING for p in parts):
        text = " de ".join(THING[p] for p in reversed(parts))                                       # chapter-summary
    else:
        return ""
    return text[:1].upper() + text[1:]


def words(task: str) -> dict[str, str]:
    if task in WHOLE:
        return {"es": WHOLE[task][0], "en": WHOLE[task][1]}
    plain = re.sub(r"[-_]+", " ", task).strip()
    english = plain[:1].upper() + plain[1:]
    return {"es": spanish(task) or english, "en": english}
