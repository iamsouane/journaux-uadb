package sn.uadb.supervision.catalogue;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/produits")
public class ProduitController {

    public record Quantite(@Min(1) @Max(1000) int quantite) {
    }

    private static final Logger log = LoggerFactory.getLogger(ProduitController.class);

    private final ProduitRepository produits;

    public ProduitController(ProduitRepository produits) {
        this.produits = produits;
    }

    @GetMapping
    public List<Produit> lister() {
        return produits.findAll();
    }

    @GetMapping("/{id}")
    public Produit lire(@PathVariable long id) {
        return produits.findById(id)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Produit inconnu"));
    }

    @PostMapping("/{id}/reservations")
    @Transactional
    public Produit reserver(@PathVariable long id, @Valid @RequestBody Quantite q) {
        lire(id);
        if (produits.reserver(id, q.quantite()) == 0) {
            log.atWarn().setMessage("Stock insuffisant pour le produit {} ({} demandés)")
                    .addArgument(id).addArgument(q.quantite())
                    .addKeyValue("event.action", "stock-insuffisant")
                    .addKeyValue("produit.id", id)
                    .log();
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Stock insuffisant");
        }
        var produit = lire(id);
        log.atInfo().setMessage("Produit {} réservé : {} unités, reste {}")
                .addArgument(id).addArgument(q.quantite()).addArgument(produit.getStock())
                .addKeyValue("event.action", "reservation")
                .addKeyValue("produit.id", id)
                .addKeyValue("produit.stock", produit.getStock())
                .log();
        return produit;
    }

    /** Réservé au rôle ADMIN (voir SecuriteCatalogue). */
    @PostMapping("/{id}/reapprovisionnements")
    @Transactional
    public Produit reapprovisionner(@PathVariable long id, @Valid @RequestBody Quantite q) {
        lire(id);
        produits.reapprovisionner(id, q.quantite());
        log.atInfo().setMessage("Produit {} réapprovisionné de {} unités").addArgument(id).addArgument(q.quantite())
                .addKeyValue("event.action", "reapprovisionnement")
                .addKeyValue("produit.id", id)
                .log();
        return lire(id);
    }
}
