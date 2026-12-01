"""Décisions pures, sans lecture matérielle ni commande de sortie."""

import math
from ..compat import ticks_diff


def risque_dessalement(
    inclinaison: float, alerte_active: bool,
    seuil_activation: float, seuil_arret: float,
) -> bool:
    """Applique une hystérésis à la valeur absolue de la gîte."""
    if not (0 <= seuil_arret < seuil_activation <= 180):
        raise ValueError("Seuils d'alerte invalides")
    if not math.isfinite(inclinaison):
        raise ValueError("Inclinaison invalide")
    angle = abs(inclinaison)
    return angle > seuil_arret if alerte_active else angle >= seuil_activation


def consigne_bome(
    angle_vent_relatif: float, angle_mort: float, ratio: float,
    bome_min: float, bome_max: float,
):
    """Angle de bôme visé (valeur absolue), ou None si le vent vient de face."""
    if not (0 <= bome_min <= bome_max <= 180 and ratio > 0 and 0 <= angle_mort <= 180):
        raise ValueError("Paramètres de guidage invalides")
    if not math.isfinite(angle_vent_relatif):
        raise ValueError("Angle de vent invalide")
    angle = abs(angle_vent_relatif)
    if angle < angle_mort:
        return None
    return min(bome_max, max(bome_min, angle * ratio))


def ordre_reglage(
    bome_deg: float, cible_deg, ordre_precedent,
    tolerance: float, hysteresis: float,
):
    """'border' si la bôme est trop ouverte, 'choquer' si trop fermée, None si réglée.

    L'hystérésis maintient l'ordre en cours jusqu'à revenir bien dans la
    tolérance, pour éviter que les bips alternent autour de la limite.
    """
    if not 0 <= hysteresis < tolerance:
        raise ValueError("Tolérance ou hystérésis de guidage invalide")
    if cible_deg is None:
        return None
    if not math.isfinite(bome_deg):
        raise ValueError("Angle de bôme invalide")
    ecart = abs(bome_deg) - cible_deg
    retour = tolerance - hysteresis
    if ecart > tolerance or (ordre_precedent == 'border' and ecart > retour):
        return 'border'
    if ecart < -tolerance or (ordre_precedent == 'choquer' and ecart < -retour):
        return 'choquer'
    return None


def mesure_perimee(mesure_ms: int, maintenant_ms: int, age_max_ms: int) -> bool:
    """Détecte une mesure trop ancienne, même au bouclage du compteur."""
    age = ticks_diff(maintenant_ms, mesure_ms)
    return age < 0 or age > age_max_ms
