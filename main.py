"""NaviCapt : interface Tkinter sur PC, surveillance embarquée sur Pico."""

import sys
import asyncio
from src import config
from src.onboard_system import OnBoardSystem


def afficher(etat: dict) -> None:
    """Affiche les mesures et les alertes à cadence limitée."""
    mesures = etat['mesures'] or {}
    reglage = etat.get('reglage') or {}
    print('état=%s gîte=%s° bôme=%s° risque=%s son=%s erreur=%s appuis=%s cap_bateau=%s° cap_bôme=%s° '
          'réglage=%s visée=%s° (%s)' % (
        etat['etat'], mesures.get('gite_deg'), mesures.get('bome_deg'),
        etat['risque'], etat['son'], etat['erreur'], etat.get('appuis', 0),
        mesures.get('cap_deg'), mesures.get('cap_bome_deg'),
        reglage.get('ordre'), reglage.get('cible_bome_deg'), reglage.get('raison')))
    if config.TELEMETRIE_USB:
        from src.telemetry import encode
        print(encode(etat))


def main() -> None:
    """Construit les pilotes et lance la boucle du prototype."""
    sur_pico = sys.implementation.name == 'micropython'
    args_pc = sys.argv[1:]
    if not sur_pico:
        # F5 dans Thonny avec Python 3 local : visualisation des vrais capteurs par USB.
        if not args_pc:
            from src.pico_viewer import main as lancer_interface
            lancer_interface()
            return
        if args_pc == ['--simulation']:
            from src.simulator_gui import main as lancer_simulation
            lancer_simulation()
            return
        config.SIMULATION = True  # --console [durée] ou durée seule : scénario console.
    else:
        # Tkinter ne s'exécute pas sous MicroPython, même si les sources PC ont été copiées.
        config.SIMULATION = False
    logger = None
    if config.SIMULATION:
        from src.drivers.simulation import SimulatedSensors, SimulatedOutput
        from src.weather import OpenMeteo
        config.METEO_ACTIVE = True
        capteurs, sortie, meteo = SimulatedSensors(), SimulatedOutput(), OpenMeteo()
        args = [a for a in sys.argv[1:] if a != '--console']
        duree_ms = int(float(args[0]) * 1000) if args else 9000
        if duree_ms <= 0:
            raise ValueError('La durée de simulation doit être positive')
        print('SIMULATION : appui automatique, zéro, gîte à 55° puis retour à plat.')
    else:
        from src.drivers.hardware import HardwareSensors, HardwareOutput, valider_cablage
        valider_cablage(config)
        from src.weather import OpenMeteo
        capteurs, sortie, meteo = HardwareSensors(config), HardwareOutput(config.AUDIO_PIN, config.VOLUME_DUTY), OpenMeteo()
        duree_ms = None
        if config.LOG_ACTIF:
            from src.run_log import RunLogger
            logger = RunLogger(period_ms=config.LOG_PERIODE_MS, max_bytes=config.LOG_TAILLE_MAX)
        print('Pico : placer la bôme dans l’axe puis appuyer sur le bouton.')
    systeme = OnBoardSystem(capteurs, sortie, meteo, logger=logger)
    try:
        asyncio.run(systeme.run(duree_ms, afficher))
    except KeyboardInterrupt:
        print('Système arrêté.')
    finally:
        if sur_pico:
            from src.weather import arret_propre
            arret_propre(meteo)


if __name__ == '__main__':
    main()
