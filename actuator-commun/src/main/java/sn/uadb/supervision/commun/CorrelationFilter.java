package sn.uadb.supervision.commun;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Collections;
import java.util.Enumeration;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Premier filtre de chaque requête HTTP : fixe l'identifiant de corrélation, puis écrit une ligne
 * de journal d'accès (méthode, chemin, statut, durée) quand la réponse part.
 *
 * <p>Placé avant Spring Security : un 401 ou un 403 est donc journalisé lui aussi, avec son
 * identifiant.
 */
public class CorrelationFilter extends OncePerRequestFilter {

    /** Logger dédié : on peut régler le niveau du journal d'accès sans toucher au reste. */
    private static final Logger acces = LoggerFactory.getLogger("journal.acces");

    @Override
    protected void doFilterInternal(HttpServletRequest requete, HttpServletResponse reponse, FilterChain suite)
            throws ServletException, IOException {
        String id = Correlation.accepterOuCreer(requete.getHeader(Correlation.ENTETE));
        MDC.put(Correlation.CLE, id);
        reponse.setHeader(Correlation.ENTETE, id);
        long debut = System.nanoTime();
        try {
            // La passerelle recopie les en-têtes de la requête entrante vers le service appelé :
            // l'identifiant créé ici doit donc y figurer, même si le client ne l'a pas envoyé.
            suite.doFilter(new AvecCorrelation(requete, id), reponse);
        } finally {
            journaliser(requete, reponse, System.nanoTime() - debut);
            MDC.remove(Correlation.CLE);
        }
    }

    private static void journaliser(HttpServletRequest requete, HttpServletResponse reponse, long dureeNs) {
        int statut = reponse.getStatus();
        // Les noms suivent ECS (Elastic Common Schema) : Kibana et les tableaux de bord les connaissent
        var ligne = statut >= 500 ? acces.atWarn() : acces.atInfo();
        ligne.setMessage("{} {} {} {} ms")
                .addArgument(requete.getMethod())
                .addArgument(requete.getRequestURI())
                .addArgument(statut)
                .addArgument(dureeNs / 1_000_000)
                .addKeyValue("event.category", "web")
                .addKeyValue("event.type", "access")
                .addKeyValue("http.request.method", requete.getMethod())
                .addKeyValue("url.path", requete.getRequestURI())
                .addKeyValue("http.response.status_code", statut)
                // ECS : durée en nanosecondes
                .addKeyValue("event.duration", dureeNs)
                .log();
    }

    /** Requête dont l'en-tête de corrélation vaut toujours l'identifiant retenu. */
    static final class AvecCorrelation extends HttpServletRequestWrapper {

        private final String id;

        AvecCorrelation(HttpServletRequest requete, String id) {
            super(requete);
            this.id = id;
        }

        @Override
        public String getHeader(String nom) {
            return Correlation.ENTETE.equalsIgnoreCase(nom) ? id : super.getHeader(nom);
        }

        @Override
        public Enumeration<String> getHeaders(String nom) {
            return Correlation.ENTETE.equalsIgnoreCase(nom)
                    ? Collections.enumeration(java.util.List.of(id)) : super.getHeaders(nom);
        }

        @Override
        public Enumeration<String> getHeaderNames() {
            var noms = Collections.list(super.getHeaderNames());
            if (noms.stream().noneMatch(Correlation.ENTETE::equalsIgnoreCase)) {
                noms.add(Correlation.ENTETE);
            }
            return Collections.enumeration(noms);
        }
    }
}
