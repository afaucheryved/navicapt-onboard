"""Guidage de la bôme : bips aigus pour border, graves pour choquer."""
import unittest

from src.functions.determine_actions import consigne_bome, ordre_reglage
from src.functions.do_actions import AlerteSonore, instructions_sonores
from src.drivers.simulation import SimulatedOutput
from src.onboard_system import OnBoardSystem
from src.boat_view import texte_reglage, texte_son
from tests.test_prototype import Clock, Sensors, settings


class Decisions(unittest.TestCase):
    def test_consigne(self):
        args = (40, 0.5, 10, 85)
        self.assertIsNone(consigne_bome(30, *args))        # face au vent
        self.assertEqual(consigne_bome(-50, *args), 25)     # au près, bâbord
        self.assertEqual(consigne_bome(90, *args), 45)      # travers
        self.assertEqual(consigne_bome(180, *args), 85)     # vent arrière, borné
        with self.assertRaises(ValueError):
            consigne_bome(float('nan'), *args)

    def test_ordre_et_hysteresis(self):
        o = None
        suite = []
        for bome in (50, 40, 35, 30, 20, 15, 26):  # visée 30°, tolérance 8, hystérésis 3
            o = ordre_reglage(bome, 30, o, 8, 3)
            suite.append(o)
        self.assertEqual(suite, ['border', 'border', None, None, 'choquer', 'choquer', None])
        self.assertEqual(ordre_reglage(-50, 30, None, 8, 3), 'border')  # côté indifférent
        self.assertIsNone(ordre_reglage(50, None, 'border', 8, 3))


class Sons(unittest.TestCase):
    def test_un_seul_motif_et_frequences(self):
        out = SimulatedOutput()
        border, choquer = AlerteSonore(out, 120, 600, 3000), AlerteSonore(out, 120, 600, 800)
        instructions_sonores('border', border, choquer)
        border.update(0); choquer.update(0)
        self.assertEqual((out.active, out.frequence), (True, 3000))
        instructions_sonores('choquer', border, choquer)
        border.update(10); choquer.update(10)
        self.assertEqual((out.active, out.frequence), (True, 800))
        instructions_sonores(None, border, choquer)
        self.assertFalse(out.active)

    def test_motif_eteint_ne_coupe_pas_les_autres(self):
        out = SimulatedOutput()
        alarme, border = AlerteSonore(out, 150, 350, 2000), AlerteSonore(out, 120, 600, 3000)
        border.set_active(True); border.update(0)
        alarme.set_active(False)
        self.assertTrue(out.active)


class Systeme(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.sensors = Sensors(self.clock)
        self.out = SimulatedOutput()
        self.system = OnBoardSystem(self.sensors, self.out,
                                    config=settings(ALPHA=1, LECTURE_TOLERANCE_MS=250),
                                    horloge=self.clock)
        self.system.initialize()
        self.system.calibrate()
        for i in range(10):
            self.tick(100 + i * 50)
        self.assertEqual(self.system.etat, 'fonctionnement')
        cap = self.system.mesures['cap_deg']
        # Vent de travers : bôme visée à 45°.
        self.system.cache_meteo = {'vent_kn': 10, 'direction_vent_deg': (cap + 90) % 360}
        self.system.meteo_ms = self.clock.now
        self.t = 700

    def tick(self, now):
        self.clock.now = now
        self.system.step(now)

    def bome(self, angle):
        self.sensors.boom = 20 + angle  # zéro calibré à 20°
        self.t += 50
        self.tick(self.t)
        return self.system.snapshot()

    def test_border_choquer_regle(self):
        s = self.bome(80)  # trop ouverte pour un vent de travers
        self.assertEqual(s['reglage']['ordre'], 'border')
        self.assertEqual(s['reglage']['cible_bome_deg'], 45)
        self.assertEqual(self.out.frequence, 3000)
        self.assertIn('TIRER', texte_reglage(s)[0])
        s = self.bome(5)  # trop fermée
        self.assertEqual(s['reglage']['ordre'], 'choquer')
        self.assertEqual(self.out.frequence, 800)
        self.assertIn('RELÂCHER', texte_reglage(s)[0])
        s = self.bome(-45)
        self.assertIsNone(s['reglage']['ordre'])
        self.assertFalse(self.out.active)
        self.assertIn('BIEN RÉGLÉE', texte_reglage(s)[0])

    def test_alarme_de_gite_prioritaire(self):
        self.bome(5)
        self.sensors.roll = 55
        s = self.bome(5)
        self.assertTrue(s['risque'])
        self.assertIsNone(s['reglage']['ordre'])
        self.assertEqual(self.out.frequence, 2000)
        self.assertEqual(texte_son(s) if s['son'] else 'ALARME', 'ALARME')

    def test_sans_meteo_ni_face_au_vent(self):
        self.system.cache_meteo = None
        s = self.bome(5)
        self.assertEqual(s['reglage']['raison'], 'météo indisponible')
        self.assertFalse(self.out.active)
        cap = self.system.mesures['cap_deg']
        self.system.cache_meteo = {'vent_kn': 10, 'direction_vent_deg': (cap + 20) % 360}
        self.system.meteo_ms = self.clock.now
        s = self.bome(5)
        self.assertIn('face au vent', s['reglage']['raison'])

    def test_defaut_coupe_le_guidage(self):
        self.bome(5)
        self.sensors.failure = True
        for _ in range(8):
            s = self.bome(5)
        self.assertEqual(s['etat'], 'defaut')
        self.assertIsNone(s['reglage']['ordre'])
        self.assertFalse(self.system.son_border.active)


if __name__ == '__main__':
    unittest.main()
