"""What your engineer calls the other drivers."""
import unittest

from brain import local_answer, telemetry_for_ai
from names import driver_name, say_name, shown_name
from style import Style
from test_engineer import snap


class NamesTest(unittest.TestCase):
    def test_out_loud(self):
        for name, said in {
            "NORRIS": "Norris", "DE VRIES": "De Vries", "Max Verstappen": "Max Verstappen", "Jean-Éric": "Jean-Éric", "O'WARD": "O'Ward",
            "xX_F4st_Lando_Xx": "Fast Lando", "FastLando44": "Fast Lando", "Lando4Norris": "Lando Norris", "TTV_SpeedyGonz": "Speedy Gonz",
            "[KDR] Tim": "Tim", "KDR": "KDR", "M4X": "Max", "S1MON_RACES": "Simon Races", "Müller77": "Müller", "Maxx": "Maxx",
            "McLovin": "McLovin", "Xander Cox": "Xander Cox", "𝓛𝓪𝓷𝓭𝓸": "Lando", "ツNinjaツ": "Ninja", "SimRacerProGamer1998": "Sim Racer Pro",
        }.items():
            with self.subTest(name=name):
                self.assertEqual(say_name(name, 33), said)

    def test_the_car_number_if_there_is_no_name(self):
        for name in ("", "Player", "PLAYER", "Player #7", "unknown", "12345", "___", "Иван", "qwrtzp", "A"):
            with self.subTest(name=name):
                self.assertEqual((say_name(name, 33), say_name(name)), ("number 33", ""))
        self.assertEqual(driver_name(None), "")

    def test_on_the_board(self):
        board = lambda name, number=33: shown_name({"name": name, "number": number})
        self.assertEqual([board("xX_F4st_Xx"), board("Иван"), board("Player"), board("Player", 0), shown_name(None), shown_name({"name": "Ann"})],
                         ["xX_F4st_Xx", "Иван", "Number 33", "", "", "Ann"])

    def test_answers(self):
        tags = ["xX_S1mon_Xx", "BO", "CEES", "ME", "Player", "EVA"] + ["Player"] * 16
        for fmt in (2024, 2025, 2026):
            with self.subTest(fmt=fmt):
                ask = lambda position: local_answer("who's behind", snap(fmt=fmt, position=position, names=tags, numbers=range(10, 34)), {}, {})
                self.assertEqual(ask(2), "Simon is 1.8 seconds ahead. Bo is 2.5 seconds behind.")
                self.assertEqual(ask(4), "Cees is 1.8 seconds ahead. Number 14 is 2.5 seconds behind.")
                self.assertEqual(ask(1), "Nobody ahead. Simon is 2.5 seconds behind.")
        self.assertEqual(local_answer("gap", snap(names=["Player"] * 24), {}, {}), "1.8 to the car ahead. 2.5 to the car behind.")
        data = telemetry_for_ai(snap(position=2, names=tags), {}, Style().report())
        self.assertEqual((data["car_ahead"]["name"], data["car_behind"]["name"]), ("Simon", "Bo"))


if __name__ == "__main__":
    unittest.main()