"""Orchestration : attente → calibration → fonctionnement, ou défaut explicite."""

import asyncio
from . import config as reglage
from .compat import ticks_ms, ticks_diff, sleep_ms
from .functions import get_functions as get
from .functions.determine_actions import (
    risque_dessalement, mesure_perimee, consigne_bome, ordre_reglage,
)
from .functions.do_actions import (
    AlerteSonore, bips_demarrage, bip_calibration_reussie, instructions_sonores,
    set_alerte_dessalement, update_alerte_sonore, arreter_sorties,
)


class OnBoardSystem:
    """Coordonne des pilotes réels ou simulés avec les mêmes décisions."""

    def __init__(
        self, capteurs: object, sortie: object, meteo: object = None,
        config: object = reglage, horloge: object = ticks_ms, logger: object = None,
    ) -> None:
        """Prépare les composants, les états et les références."""
        risque_dessalement(0, False, config.SEUIL_ACTIVATION, config.SEUIL_ARRET)
        if not 0 < config.ALPHA <= 1 or config.PERIODE_MS <= 0:
            raise ValueError('Filtre ou période invalide')
        if config.CALIBRATION_ECHANTILLONS < 2 or config.ANTI_REBOND_MS < 0:
            raise ValueError('Calibration ou anti-rebond invalide')
        self.logger = logger
        self.appuis = 0
        self.capteurs = capteurs
        self.config = config
        self.horloge = horloge
        self.meteo = meteo
        self.alerte = AlerteSonore(sortie, config.BIP_ON_MS, config.BIP_OFF_MS,
                                   config.FREQUENCE_HZ)
        self.guidage_actif = getattr(config, 'GUIDAGE_ACTIF', False)
        if self.guidage_actif:
            consigne_bome(90, config.GUIDAGE_ANGLE_MORT_DEG, config.GUIDAGE_RATIO,
                          config.GUIDAGE_BOME_MIN_DEG, config.GUIDAGE_BOME_MAX_DEG)
            ordre_reglage(0, None, None, config.GUIDAGE_TOLERANCE_DEG,
                          config.GUIDAGE_HYSTERESIS_DEG)
        on_ms = getattr(config, 'GUIDAGE_ON_MS', 120)
        off_ms = getattr(config, 'GUIDAGE_OFF_MS', 600)
        self.son_border = AlerteSonore(sortie, on_ms, off_ms,
                                       getattr(config, 'FREQUENCE_BORDER_HZ', 3000))
        self.son_choquer = AlerteSonore(sortie, on_ms, off_ms,
                                        getattr(config, 'FREQUENCE_CHOQUER_HZ', 800))
        self.ordre = None
        self.cible_bome = None
        self.raison_guidage = 'surveillance non armée'
        self.etat = 'attente'
        self.erreur = None
        self.offset_bome = None
        self.mesures = None
        self.inclinaison_filtree = None
        self.risque = False
        self.cache_meteo = None
        self.meteo_ms = None
        self.erreur_meteo = None
        self._pret = False
        self._brut = False
        self._stable = False
        self._changement_ms = horloge()
        self._calibration = []
        self._echec_ms = None
        self.lectures_ratees = 0
        self.derniere_erreur_lecture = None

    def _defaut(self, message: str) -> None:
        """Signale le défaut et exige un nouvel appui pour reprendre."""
        self.etat = 'defaut'
        self.erreur = message
        self.offset_bome = None
        self.inclinaison_filtree = None
        self._calibration = []
        self._echec_ms = None
        self.risque = False
        # Un capteur qui a décroché (faux contact, coupure d'alimentation) revient
        # souvent non configuré : le prochain appui doit le réinitialiser, sinon la
        # recalibration relit un capteur muet et retombe aussitôt en défaut.
        self._pret = False
        self._guider(None, None, 'défaut capteur')
        # Au prototype, même son pour risque et défaut ; la console les distingue.
        set_alerte_dessalement(True, self.alerte)

    def initialize(self) -> None:
        """Initialise les capteurs, sinon mémorise un défaut matériel."""
        self._pret = False
        try:
            self.capteurs.initialize()
            self._pret = True
            self.etat = 'attente'
            self.erreur = None
            self.offset_bome = None
            self.mesures = None
            self.inclinaison_filtree = None
            self._echec_ms = None
            self.risque = False
            set_alerte_dessalement(False, self.alerte)
            self._guider(None, None, 'surveillance non armée')
        except (OSError, ValueError) as erreur:
            self._defaut(str(erreur))

    def calibrate(self) -> None:
        """Demande plusieurs mesures stables avec la bôme dans l'axe."""
        if self.etat == 'fonctionnement' and self.risque:
            return  # Ne pas interrompre une alerte pour refaire le zéro.
        if not self._pret:
            self.initialize()
        if self._pret:
            self.etat = 'calibration'
            self._calibration = []
            self.offset_bome = None
            self.erreur = None
            self.risque = False
            set_alerte_dessalement(False, self.alerte)
            self._guider(None, None, 'calibration en cours')

    def _guider(self, ordre, cible, raison: str) -> None:
        """Mémorise la consigne et commande les bips aigus/graves."""
        self.ordre, self.cible_bome, self.raison_guidage = ordre, cible, raison
        instructions_sonores(ordre, self.son_border, self.son_choquer)

    def _update_guidage(self, maintenant: int) -> None:
        """Compare la bôme à l'angle visé selon le vent Météo-France."""
        c = self.config
        if not self.guidage_actif:
            return self._guider(None, None, 'guidage désactivé')
        if self.risque:
            return self._guider(None, None, 'alerte de gîte prioritaire')
        meteo = self.cache_meteo
        if (meteo is None or self.meteo_ms is None
                or mesure_perimee(self.meteo_ms, maintenant, c.METEO_AGE_MAX_MS)):
            return self._guider(None, None, 'météo indisponible')
        if meteo['vent_kn'] < c.GUIDAGE_VENT_MIN_KN:
            return self._guider(None, None, 'vent trop faible')
        relatif = (meteo['direction_vent_deg'] - self.mesures['cap_deg']) % 360
        relatif = relatif - 360 if relatif > 180 else relatif
        cible = consigne_bome(relatif, c.GUIDAGE_ANGLE_MORT_DEG, c.GUIDAGE_RATIO,
                              c.GUIDAGE_BOME_MIN_DEG, c.GUIDAGE_BOME_MAX_DEG)
        if cible is None:
            return self._guider(None, None, 'face au vent : pas de réglage possible')
        ordre = ordre_reglage(self.mesures['bome_zero_deg'], cible, self.ordre,
                              c.GUIDAGE_TOLERANCE_DEG, c.GUIDAGE_HYSTERESIS_DEG)
        self._guider(ordre, cible, 'bôme réglée' if ordre is None else
                     ('bôme trop ouverte' if ordre == 'border' else 'bôme trop fermée'))

    def _update_sons(self) -> None:
        """Fait avancer tous les motifs ; seul un motif actif écrit sur la sortie."""
        maintenant = self.horloge()
        update_alerte_sonore(maintenant, self.alerte)
        update_alerte_sonore(maintenant, self.son_border)
        update_alerte_sonore(maintenant, self.son_choquer)

    def update_button(self, appuye: bool, maintenant_ms: int) -> None:
        """Déclenche une seule calibration par appui stabilisé."""
        if appuye != self._brut:
            self._brut = appuye
            self._changement_ms = maintenant_ms
        if ticks_diff(maintenant_ms, self._changement_ms) >= self.config.ANTI_REBOND_MS:
            if self._stable != self._brut:
                self._stable = self._brut
                if self._stable:
                    self.appuis += 1
                    self.calibrate()

    def _calibration_step(self, cap_bateau: float, cap_bome: float) -> None:
        """Valide la stabilité angulaire avant d'enregistrer le zéro."""
        delta = get.get_bome_angle(cap_bateau, cap_bome, 0)
        if self._calibration:
            delta = self._calibration[0] + get.get_bome_angle(
                self._calibration[0], delta, 0)
        self._calibration.append(delta)
        if max(self._calibration) - min(self._calibration) > self.config.CALIBRATION_ECART_MAX_DEG:
            raise ValueError('Bôme instable : la maintenir dans l’axe puis réappuyer')
        if len(self._calibration) >= self.config.CALIBRATION_ECHANTILLONS:
            self.offset_bome = sum(self._calibration) / len(self._calibration)
            self.etat = 'fonctionnement'
            self._calibration = []

    def step(self, maintenant_ms: int) -> None:
        """Exécute un cycle acquisition, décision et commande des sorties."""
        try:
            self.update_button(get.get_bouton_data(self.capteurs), maintenant_ms)
            if self._pret:
                debut = self.horloge()
                try:
                    self.capteurs.refresh()
                    if mesure_perimee(debut, self.horloge(), self.config.AGE_MESURE_MAX_MS):
                        raise OSError('Acquisition trop lente : mesures périmées')
                except OSError as erreur:
                    # Un raté I2C passager (ex. [Errno 110] ETIMEDOUT quand un câble
                    # bouge) saute ce cycle en gardant les dernières mesures, dont la
                    # date fait foi pour mesures_valides. Le défaut n'est déclaré que si
                    # les échecs durent LECTURE_TOLERANCE_MS.
                    if self._echec_ms is None:
                        self._echec_ms = debut
                    self.lectures_ratees += 1
                    self.derniere_erreur_lecture = str(erreur)
                    if ticks_diff(self.horloge(), self._echec_ms) >= self.config.LECTURE_TOLERANCE_MS:
                        raise
                    self._update_sons()
                    return
                self._echec_ms = None
                bateau = get.get_boussole_bateau_data(self.capteurs)
                bome = get.get_boussole_bome_data(self.capteurs)
                acceleration = get.get_accelerometre_data(self.capteurs)
                cap_bateau = get.get_bateau_cap(bateau)
                cap_bome = get.get_bome_cap(bome)
                inclinaison = get.get_inclinaison(acceleration)
                # Lisser le plus court écart évite une discontinuité à ±180°.
                if self.inclinaison_filtree is None:
                    self.inclinaison_filtree = inclinaison
                else:
                    ecart = get.get_bome_angle(self.inclinaison_filtree, inclinaison, 0)
                    self.inclinaison_filtree = (
                        get.filtrer_passe_bas(self.inclinaison_filtree + ecart,
                                              self.inclinaison_filtree, self.config.ALPHA)
                        + 180) % 360 - 180
                if self.etat == 'calibration':
                    if abs(inclinaison) > self.config.CALIBRATION_GITE_MAX_DEG:
                        raise ValueError('Zéro refusé : vérifier la gîte et les axes du capteur')
                    self._calibration_step(cap_bateau, cap_bome)
                self.mesures = {'mesure_ms': debut, 'cap_deg': cap_bateau,
                                'cap_bome_deg': cap_bome,
                                'gite_deg': self.inclinaison_filtree,
                                'acceleration_ms2': acceleration,
                                # L'angle physique est la différence des deux caps, dès la première mesure.
                                'bome_brute_deg': get.get_bome_angle(cap_bateau, cap_bome, 0),
                                'bome_deg': get.get_bome_angle(cap_bateau, cap_bome, 0),
                                'bome_zero_deg': None if self.offset_bome is None else
                                get.get_bome_angle(cap_bateau, cap_bome, self.offset_bome)}
                if self.etat == 'fonctionnement':
                    self.risque = risque_dessalement(
                        self.inclinaison_filtree, self.risque,
                        self.config.SEUIL_ACTIVATION, self.config.SEUIL_ARRET)
                    if self.risque:
                        self._guider(None, None, 'alerte de gîte prioritaire')
                    set_alerte_dessalement(self.risque, self.alerte)
                    self._update_guidage(debut)
        except (OSError, ValueError) as erreur:
            self._defaut(str(erreur))
        self._update_sons()

    async def update_weather(self) -> None:
        """Actualise le cache sans effacer la dernière météo en cas d'erreur."""
        from .weather import connecter_wifi
        try:
            if not self.config.SIMULATION:
                await connecter_wifi(self.config.METEO_TIMEOUT_MS)
            donnees = await get.get_meteo_data(
                self.config.LATITUDE, self.config.LONGITUDE,
                self.config.METEO_TIMEOUT_MS, self.meteo)
            self.cache_meteo = donnees
            self.meteo_ms = self.horloge()
            self.erreur_meteo = None
        except Exception as erreur:
            self.erreur_meteo = str(erreur)

    async def _weather_loop(self) -> None:
        """Planifie les mises à jour météo à cadence lente."""
        while True:
            await self.update_weather()
            # Après un échec (partage coupé, réseau introuvable…), réessayer vite.
            await sleep_ms(self.config.METEO_PERIODE_MS if self.erreur_meteo is None
                           else self.config.METEO_REESSAI_MS)

    def _etat_wifi(self, maintenant: int):
        """État Wi-Fi relu au plus une fois par seconde (l'instantané est fréquent)."""
        if not self.config.METEO_ACTIVE or self.meteo is None:
            return None
        cache = getattr(self, '_wifi_cache', None)
        if cache is None or not 0 <= ticks_diff(maintenant, cache[0]) < 1000:
            from .weather import etat_wifi
            try:
                cache = (maintenant, etat_wifi())
            except Exception as erreur:
                cache = (maintenant, {'mode': 'pico', 'connecte': False, 'ssid': None,
                                      'ip': None, 'statut': str(erreur)})
            self._wifi_cache = cache
        return cache[1].copy()

    def snapshot(self) -> dict:
        """Expose l'état et la fraîcheur des mesures et de la météo."""
        maintenant = self.horloge()
        return {'etat': self.etat, 'erreur': self.erreur,
                'bouton': self._stable, 'bouton_brut': self._brut, 'appuis': self.appuis,
                'mesures': None if self.mesures is None else self.mesures.copy(),
                'mesures_valides': self.etat == 'fonctionnement' and self.mesures is not None
                and not mesure_perimee(self.mesures['mesure_ms'], maintenant,
                                       self.config.AGE_MESURE_MAX_MS),
                'risque': self.risque, 'son': self.alerte.son or self.son_border.son or self.son_choquer.son,
                'reglage': {'ordre': self.ordre, 'cible_bome_deg': self.cible_bome,
                            'raison': self.raison_guidage},
                'lectures_ratees': self.lectures_ratees,
                'derniere_erreur_lecture': self.derniere_erreur_lecture,
                'meteo': None if self.cache_meteo is None else self.cache_meteo.copy(),
                'meteo_perimee': self.meteo_ms is None or mesure_perimee(
                    self.meteo_ms, maintenant, self.config.METEO_AGE_MAX_MS),
                'erreur_meteo': self.erreur_meteo,
                'wifi': self._etat_wifi(maintenant),
                'meteo_age_ms': None if self.meteo_ms is None else ticks_diff(maintenant, self.meteo_ms),
                'erreur_log': None if self.logger is None else self.logger.error}

    async def run(self, duree_ms: int = None, observer: object = None) -> None:
        """Lance le système et garantit l'arrêt des sorties à la sortie."""
        tache_meteo = None
        debut = self.horloge()
        derniere_publication = None
        try:
            if self.logger is not None:
                self.logger.event('demarrage', instantane=self.snapshot())
            if not self.config.SIMULATION:
                await bips_demarrage(self.alerte.sortie, self.config.FREQUENCE_HZ)
            self.initialize()
            if self.config.METEO_ACTIVE and self.meteo is not None:
                tache_meteo = asyncio.create_task(self._weather_loop())
            while duree_ms is None or ticks_diff(self.horloge(), debut) < duree_ms:
                cycle = self.horloge()
                etat_avant = self.etat
                self.step(cycle)
                if self.logger is not None:
                    self.logger.observe(self.snapshot())
                if observer is not None and (derniere_publication is None or
                        ticks_diff(cycle, derniere_publication) >= 250):
                    observer(self.snapshot())
                    derniere_publication = cycle
                if (not self.config.SIMULATION and etat_avant == 'calibration'
                        and self.etat == 'fonctionnement'):
                    await bip_calibration_reussie(self.alerte.sortie,
                                                  self.config.FREQUENCE_HZ)
                await sleep_ms(max(1, self.config.PERIODE_MS - ticks_diff(self.horloge(), cycle)))
        finally:
            if tache_meteo is not None:
                tache_meteo.cancel()
                try:
                    await tache_meteo
                except asyncio.CancelledError:
                    pass
            arreter_sorties(self.alerte, self.son_border, self.son_choquer)
            if self.logger is not None:
                self.logger.event('arret', instantane=self.snapshot())
