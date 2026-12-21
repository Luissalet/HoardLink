"""``parse_when``: the date and time a phrase names, in Spanish and English (now is fixed: Tuesday 22 December 2026, 10:30)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from hoard_link.dates import parse_when

NOW = "2026-12-22T10:30:00"

#: phrase, at, end, rule, what is left. ``at`` None: there is no date in it.
CASES = [
    ("dentista el jueves a las 5", "2026-12-24T17:00:00", None, "", "dentista"),
    ("Dentista jueves 17:30", "2026-12-24T17:30:00", None, "", "Dentista"),
    ("cena con Marta el sábado a las 9", "2026-12-26T21:00:00", None, "", "cena con Marta"),
    ("comida con mi madre mañana a las 2", "2026-12-23T14:00:00", None, "", "comida con mi madre"),
    ("reunión mañana de 10 a 12", "2026-12-23T10:00:00", "2026-12-23T12:00:00", "", "reunión"),
    ("reunión de 10 a 12 mañana por la mañana", "2026-12-23T10:00:00", "2026-12-23T12:00:00", "", "reunión"),
    ("yoga los martes y jueves a las 19:00 hasta junio", "2026-12-22T19:00:00", None, "FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20270630T235959", "yoga"),
    ("clase de inglés cada lunes de 18 a 19:30", "2026-12-28T18:00:00", "2026-12-28T19:30:00", "FREQ=WEEKLY;BYDAY=MO", "clase de inglés"),
    ("vacaciones del 23 de diciembre al 3 de enero", "2026-12-23", "2027-01-03", "", "vacaciones"),
    ("congreso del 3 al 7 de febrero", "2027-02-03", "2027-02-07", "", "congreso"),
    ("llamar al banco en 2 horas", "2026-12-22T12:30:00", None, "", "llamar al banco"),
    ("sacar la pizza en 20 minutos", "2026-12-22T10:50:00", None, "", "sacar la pizza"),
    ("en dos horas", "2026-12-22T12:30:00", None, "", ""),
    ("el jueves a las 5", "2026-12-24T17:00:00", None, "", ""),
    ("mañana por la tarde", "2026-12-23T17:00:00", None, "", ""),
    ("mañana por la mañana", "2026-12-23T09:00:00", None, "", ""),
    ("esta tarde", "2026-12-22T17:00:00", None, "", ""),
    ("esta noche", "2026-12-22T21:00:00", None, "", ""),
    ("la semana que viene", "2026-12-28", None, "", ""),
    ("terminar el capítulo 4 antes del viernes, 3 horas", "2026-12-25", None, "", "terminar el capítulo 4"),
    ("entregar la memoria para el 15 de enero", "2027-01-15", None, "", "entregar la memoria"),
    ("pagar el alquiler el día 5 de cada mes", "2027-01-05", None, "FREQ=MONTHLY;BYMONTHDAY=5", "pagar el alquiler"),
    ("comité el primer lunes de cada mes a las 9:30", "2027-01-04T09:30:00", None, "FREQ=MONTHLY;BYDAY=1MO", "comité"),
    ("cumpleaños de Ana cada 14 de marzo", "2027-03-14", None, "FREQ=YEARLY", "cumpleaños de Ana"),
    ("regar las plantas cada 3 días", "2026-12-22", None, "FREQ=DAILY;INTERVAL=3", "regar las plantas"),
    ("cambiar las sábanas cada dos semanas", "2026-12-22", None, "FREQ=WEEKLY;INTERVAL=2", "cambiar las sábanas"),
    ("llamada con el cliente a las 10 hora de Nueva York", "2026-12-22T10:00:00", None, "", "llamada con el cliente"),
    ("vuelo a Lisboa mañana a las 6", "2026-12-23T06:00:00", None, "", "vuelo a Lisboa"),
    ("cine hoy a las 8", "2026-12-22T20:00:00", None, "", "cine"),
    ("fisio 9h", "2026-12-23T09:00:00", None, "", "fisio"),
    ("gimnasio de 7 a 8 de la mañana mañana", "2026-12-23T07:00:00", "2026-12-23T08:00:00", "", "gimnasio"),
    ("escribir 2h mañana a las 10", "2026-12-23T10:00:00", "2026-12-23T12:00:00", "", "escribir"),
    ("escribir hora y media el domingo a las 11", "2026-12-27T11:00:00", "2026-12-27T12:30:00", "", "escribir"),
    ("tomar café con Pablo pasado mañana a las cinco y media", "2026-12-24T17:30:00", None, "", "tomar café con Pablo"),
    ("médico el 14 a las 12:15", "2027-01-14T12:15:00", None, "", "médico"),
    ("ITV 14/1", "2027-01-14", None, "", "ITV"),
    ("concierto 30/01/2027 21:00", "2027-01-30T21:00:00", None, "", "concierto"),
    ("fin de semana en la sierra", "2026-12-26", "2026-12-27", "", "en la sierra"),
    ("cenar en Nochevieja a las 21", "2026-12-31T21:00:00", None, "", "cenar"),
    ("renovar el DNI a finales de enero", "2027-01-31", None, "", "renovar el DNI"),
    ("Dentist Thursday at 5pm", "2026-12-24T17:00:00", None, "", "Dentist"),
    ("lunch with Sara tomorrow 1pm to 2:30pm", "2026-12-23T13:00:00", "2026-12-23T14:30:00", "", "lunch with Sara"),
    ("standup every weekday at 9:15", "2026-12-23T09:15:00", None, "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "standup"),
    ("report due by Friday", "2026-12-25", None, "", "report"),
    ("gym on Mondays and Wednesdays at 7am", "2026-12-23T07:00:00", None, "FREQ=WEEKLY;BYDAY=MO,WE", "gym"),
    ("call mum in half an hour", "2026-12-22T11:00:00", None, "", "call mum"),
    ("trip from January 3 to January 9", "2027-01-03", "2027-01-09", "", "trip"),
    ("meeting on the 5th of every month at 10am", "2027-01-05T10:00:00", None, "FREQ=MONTHLY;BYMONTHDAY=5", "meeting"),
    ("comprar 3 manzanas", None, None, None, None),
    ("leer capítulo 7", None, None, None, None),
    ("partido 3-2", None, None, None, None),
    ("reunión a las 11 de 45 minutos", "2026-12-22T11:00:00", "2026-12-22T11:45:00", "", "reunión"),
    ("Reunión martes 5 de enero 9:00-10:30", "2027-01-05T09:00:00", "2027-01-05T10:30:00", "", "Reunión"),
    ("cumple de Marcos el sábado todo el día", "2026-12-26", None, "", "cumple de Marcos"),
    ("poner lavadora a la 1", "2026-12-22T13:00:00", None, "", "poner lavadora"),
    ("dormir a las 12 de la noche", "2026-12-23T00:00:00", None, "", "dormir"),
    ("taxi a las 5 de la mañana mañana", "2026-12-23T05:00:00", None, "", "taxi"),
    ("recoger a los niños de lunes a viernes a las 5", "2026-12-22T17:00:00", None, "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "recoger a los niños"),
    ("terapia los miércoles a las 18h durante 10 semanas", "2026-12-23T18:00:00", None, "FREQ=WEEKLY;BYDAY=WE;UNTIL=20270302T235959", "terapia"),
    ("antes del viernes", "2026-12-25", None, "", ""),
    ("llamar a Pepe el martes", "2026-12-29", None, "", "llamar a Pepe"),
    ("el martes que viene a las 10", "2026-12-29T10:00:00", None, "", ""),
    ("jueves de la semana que viene a las 4", "2026-12-31T16:00:00", None, "", ""),
    ("fiesta el viernes 25 a las 10 de la noche", "2026-12-25T22:00:00", None, "", "fiesta"),
    ("turno de noche", None, None, None, None),
    ("pan para el desayuno", None, None, None, None),
    ("comprar regalo para Marta", None, None, None, None),
    ("vence el 3 de enero el seguro", "2027-01-03", None, "", "el seguro"),
    ("reunión a las 16:00 hasta las 17:30", "2026-12-22T16:00:00", "2026-12-22T17:30:00", "", "reunión"),
    ("de 11 a 1 taller de cerámica el sábado", "2026-12-26T11:00:00", "2026-12-26T13:00:00", "", "taller de cerámica"),
]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_phrases(case):
    text, at, end, rule, rest = case
    got = parse_when(text, now=NOW, tz="Europe/Madrid")
    if at is None:
        assert got is None
        return
    assert got is not None
    assert (got["at"], got["end"], got["rule"], got["rest"]) == (at, end, rule, rest)
    assert got["all_day"] == (len(at) == 10)
    for a, b in got["spans"]:
        assert 0 <= a < b <= len(text)


def test_what_is_only_hinted_is_said():
    limit = parse_when("terminar el capítulo 4 antes del viernes, 3 horas", now=NOW)
    assert (limit["due"], limit["minutes"], limit["all_day"]) == (True, 180, True)
    assert parse_when("mañana por la tarde", now=NOW)["part"] == "afternoon"
    assert parse_when("la semana que viene", now=NOW)["span"] == "week"
    five = parse_when("a las 5", now=NOW)
    assert (five["at"], five["guess"]) == ("2026-12-22T17:00:00", "2026-12-23T05:00:00") or five["guess"] is None
    assert parse_when("a las 17:00", now=NOW)["guess"] is None
    assert parse_when("escribir 2 horas", now=NOW)["at"] is None


def test_an_hour_already_gone_is_the_next_one():
    assert parse_when("a las 9", now="2026-12-22T21:30:00")["at"] == "2026-12-23T09:00:00"
    assert parse_when("hoy a las 9", now="2026-12-22T15:00:00")["at"] == "2026-12-22T21:00:00"
    assert parse_when("a primera hora", now=NOW)["at"] == "2026-12-23T09:00:00"


def test_another_zone_keeps_its_own_clock_and_its_own_tomorrow():
    got = parse_when("llamada mañana a las 10 hora de Nueva York", now="2026-12-22T03:00:00", tz="Europe/Madrid")
    assert (got["tz"], got["at"], got["rest"]) == ("America/New_York", "2026-12-22T10:00:00", "llamada")      # there it is still the 21st
    assert parse_when("a las 10 hora de Madrid", now=NOW, tz="Europe/Madrid")["tz"] is None


def test_now_can_be_a_moment_an_epoch_or_nothing():
    aware = datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)
    assert parse_when("en 2 horas", now=aware)["at"] == "2026-12-22T11:30:00"
    assert parse_when("hoy")["at"] == datetime.now().date().isoformat()
    assert parse_when("", now=NOW) is None and parse_when(None) is None
