package sn.uadb.supervision.commande;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Size;
import java.math.BigDecimal;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClientException;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/commandes")
public class CommandeController {

    /** telephoneClient : facultatif, sert à prévenir le client (donnée personnelle). */
    public record Demande(@Min(1) long produitId, @Min(1) @Max(1000) int quantite,
                          @Size(max = 20) String telephoneClient) {
    }

    private static final Logger log = LoggerFactory.getLogger(CommandeController.class);

    private final CommandeRepository commandes;
    private final CatalogueClient catalogue;

    public CommandeController(CommandeRepository commandes, CatalogueClient catalogue) {
        this.commandes = commandes;
        this.catalogue = catalogue;
    }

    @GetMapping
    public List<Commande> lister() {
        return commandes.findTop50ByOrderByIdDesc();
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public Commande creer(@Valid @RequestBody Demande demande) {
        var produit = reserver(demande);
        var commande = commandes.save(new Commande(produit.id(), demande.quantite(),
                produit.prix().multiply(BigDecimal.valueOf(demande.quantite()))));
        // Erreur volontaire, fréquente en entreprise : le numéro du client part dans le journal.
        // Le pipeline Logstash le masque (voir infra/logstash et le rapport, section sécurité).
        log.atInfo().setMessage("Commande {} créée : {} x produit {} pour le client {}")
                .addArgument(commande.getId()).addArgument(demande.quantite()).addArgument(produit.id())
                .addArgument(demande.telephoneClient() == null ? "anonyme" : demande.telephoneClient())
                .addKeyValue("event.action", "commande-creee")
                .addKeyValue("commande.id", commande.getId())
                .addKeyValue("commande.total", commande.getTotal())
                .addKeyValue("produit.id", produit.id())
                .log();
        return commande;
    }

    private CatalogueClient.ProduitReserve reserver(Demande demande) {
        try {
            return catalogue.reserver(demande.produitId(), demande.quantite());
        } catch (HttpClientErrorException e) {
            // 404 produit inconnu, 409 stock insuffisant : erreurs du client, on les relaie
            log.atInfo().setMessage("Réservation refusée par le catalogue ({})").addArgument(e.getStatusCode().value())
                    .addKeyValue("event.action", "reservation-refusee")
                    .addKeyValue("produit.id", demande.produitId())
                    .log();
            throw new ResponseStatusException(e.getStatusCode(), "Réservation refusée par le catalogue");
        } catch (RestClientException | IllegalStateException e) {
            // Aucune instance, connexion refusée, délai dépassé, 5xx : la cause est journalisée,
            // le client ne reçoit qu'un message générique
            log.atError().setMessage("Catalogue indisponible, commande abandonnée").setCause(e)
                    .addKeyValue("event.action", "catalogue-indisponible")
                    .addKeyValue("produit.id", demande.produitId())
                    .log();
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Catalogue indisponible");
        }
    }
}
