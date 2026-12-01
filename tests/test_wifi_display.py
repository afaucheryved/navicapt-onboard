"""Affichage de l'état Wi-Fi transmis par le Pico."""
import sys
import types
import unittest
from unittest import mock

from src.boat_view import texte_wifi
from src import weather


class TexteWifi(unittest.TestCase):
    def test_ancienne_trame_sans_wifi(self):
        self.assertEqual(texte_wifi({})[0], '')

    def test_connecte(self):
        texte, _ = texte_wifi({'wifi': {'mode': 'pico', 'connecte': True, 'ssid': 'Navicapt',
                                        'ip': '192.168.137.20', 'statut': 'connecté'}})
        self.assertIn('connecté à « Navicapt »', texte)
        self.assertIn('192.168.137.20', texte)

    def test_echec(self):
        texte, _ = texte_wifi({'wifi': {'mode': 'pico', 'connecte': False, 'ssid': 'Navicapt',
                                        'ip': None, 'statut': 'mot de passe incorrect'}})
        self.assertIn('NON CONNECTÉ', texte)
        self.assertIn('Navicapt', texte)
        self.assertIn('mot de passe incorrect', texte)

    def test_pc(self):
        self.assertIn('PC', texte_wifi({'wifi': weather.etat_wifi()})[0])


class EtatWifiPico(unittest.TestCase):
    def _reseau(self, connecte):
        wlan = mock.Mock()
        wlan.active.return_value = True
        wlan.isconnected.return_value = connecte
        wlan.config.return_value = 'Navicapt'
        wlan.ifconfig.return_value = ('192.168.137.20', '', '', '')
        return types.SimpleNamespace(STA_IF=0, WLAN=lambda _: wlan)

    def test_connecte_et_echec(self):
        impl = types.SimpleNamespace(name='micropython')
        with mock.patch.object(weather.sys, 'implementation', impl), \
                mock.patch.dict(sys.modules, {'network': self._reseau(True)}):
            etat = weather.etat_wifi()
        self.assertEqual((etat['connecte'], etat['ssid'], etat['ip']),
                         (True, 'Navicapt', '192.168.137.20'))
        with mock.patch.object(weather.sys, 'implementation', impl), \
                mock.patch.dict(sys.modules, {'network': self._reseau(False)}), \
                mock.patch.dict(weather._wifi, {'ssid': 'Navicapt', 'echec': 'échec de connexion'}):
            etat = weather.etat_wifi()
        self.assertEqual((etat['connecte'], etat['ssid'], etat['statut']),
                         (False, 'Navicapt', 'échec de connexion'))


if __name__ == '__main__':
    unittest.main()


class ArretPropre(unittest.TestCase):
    """Stop pendant une requête météo : redémarrage propre plutôt que Pico figé."""

    def _lancer(self, verrou_occupe, libere_apres=None):
        import _thread
        verrou = _thread.allocate_lock()
        if verrou_occupe:
            verrou.acquire()
            if libere_apres is not None:
                import threading
                threading.Timer(libere_apres, verrou.release).start()
        machine = mock.Mock()
        with mock.patch.dict(sys.modules, {'machine': machine}):
            weather.arret_propre(types.SimpleNamespace(verrou=verrou), attente_ms=300)
        return machine.reset.called

    def test_rien_en_cours(self):
        self.assertFalse(self._lancer(False))

    def test_requete_qui_finit_vite(self):
        self.assertFalse(self._lancer(True, libere_apres=0.05))

    def test_requete_bloquee(self):
        self.assertTrue(self._lancer(True))
