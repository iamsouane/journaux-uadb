package sn.uadb.supervision.commun;

import java.util.UUID;
import java.util.regex.Pattern;
import org.slf4j.MDC;

/**
 * Identifiant de corrélation : le même pour toutes les lignes de journal d'une requête, quel que
 * soit le service qui les écrit. Il voyage dans l'en-tête {@value #ENTETE} et est rangé dans le MDC,
 * d'où le format ECS le copie dans chaque ligne JSON.
 */
public final class Correlation {

    public static final String ENTETE = "X-Correlation-Id";

    /** Clé MDC ; devient le champ JSON {@code correlation.id}. */
    public static final String CLE = "correlation.id";

    /**
     * Valeur reçue d'un client : on ne la croit pas sur parole. Un retour à la ligne permettrait de
     * forger une fausse ligne de journal, une valeur géante de gonfler chaque document indexé.
     */
    private static final Pattern VALIDE = Pattern.compile("[A-Za-z0-9-]{8,64}");

    private Correlation() {
    }

    /** Garde l'identifiant reçu s'il est sûr, sinon en crée un. */
    public static String accepterOuCreer(String recu) {
        return recu != null && VALIDE.matcher(recu).matches() ? recu : UUID.randomUUID().toString();
    }

    /** Identifiant de la requête en cours sur ce fil, ou null. */
    public static String courant() {
        return MDC.get(CLE);
    }
}
