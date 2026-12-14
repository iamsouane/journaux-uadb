package sn.uadb.supervision.catalogue;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;

/** Ce que le service écrit dans son journal, au format JSON ECS lu par Logstash. */
@SpringBootTest(properties = {"SUPERVISION_PASSWORD=sup", "ADMIN_PASSWORD=adm", "EUREKA_PASSWORD=x",
        "eureka.client.enabled=false", "logging.structured.format.console=ecs"})
@AutoConfigureMockMvc
@ExtendWith(OutputCaptureExtension.class)
class JournauxCatalogueTests {

    private static final ObjectMapper JSON = new ObjectMapper();

    @Autowired
    MockMvc mvc;
    @Autowired
    JdbcTemplate sql;

    @AfterEach
    void remettreLeStock() {
        sql.update("update produit set stock = 3 where id = 4");
    }

    /** Lignes JSON du journal ; échoue si une ligne n'est pas du JSON valide. */
    static List<JsonNode> lignes(CapturedOutput sortie) {
        return sortie.getOut().lines().filter(l -> l.startsWith("{")).map(l -> {
            try {
                return JSON.readTree(l);
            } catch (Exception e) {
                throw new AssertionError("ligne illisible : " + l, e);
            }
        }).toList();
    }

    static JsonNode acces(CapturedOutput sortie, String chemin) {
        return lignes(sortie).stream()
                .filter(l -> "access".equals(l.at("/event/type").asText()))
                .filter(l -> chemin.equals(l.at("/url/path").asText()))
                .reduce((a, b) -> b).orElseThrow(() -> new AssertionError("pas de ligne d'accès pour " + chemin));
    }

    @Test
    void chaqueRequeteDonneUneLigneEcsAvecSonIdentifiant(CapturedOutput sortie) throws Exception {
        mvc.perform(get("/api/produits").header("X-Correlation-Id", "essai-correlation-0001"))
                .andExpect(status().isOk())
                .andExpect(header().string("X-Correlation-Id", "essai-correlation-0001"));

        var ligne = acces(sortie, "/api/produits");
        assertThat(ligne.at("/correlation/id").asText()).isEqualTo("essai-correlation-0001");
        assertThat(ligne.at("/http/response/status_code").asInt()).isEqualTo(200);
        assertThat(ligne.at("/http/request/method").asText()).isEqualTo("GET");
        assertThat(ligne.at("/service/name").asText()).isEqualTo("catalogue-service");
        assertThat(ligne.at("/log/level").asText()).isEqualTo("INFO");
        assertThat(ligne.at("/@timestamp").asText()).isNotEmpty();
        assertThat(ligne.at("/ecs/version").asText()).isNotEmpty();
    }

    @Test
    void sansIdentifiantLeServiceEnCreeUn(CapturedOutput sortie) throws Exception {
        String id = mvc.perform(get("/api/produits")).andReturn().getResponse().getHeader("X-Correlation-Id");

        assertThat(id).matches("[0-9a-f-]{36}");
        assertThat(acces(sortie, "/api/produits").at("/correlation/id").asText()).isEqualTo(id);
    }

    @Test
    void unIdentifiantDangereuxEstRemplace(CapturedOutput sortie) throws Exception {
        // Un retour à la ligne permettrait de forger une fausse ligne dans un journal texte
        String id = mvc.perform(get("/api/produits").header("X-Correlation-Id", "abc\n{\"log.level\":\"ERROR\"}"))
                .andReturn().getResponse().getHeader("X-Correlation-Id");

        assertThat(id).doesNotContain("\n").matches("[0-9a-f-]{36}");
    }

    @Test
    void lesRefusDeSecuriteSontJournalises(CapturedOutput sortie) throws Exception {
        mvc.perform(get("/actuator/metrics")).andExpect(status().isUnauthorized());

        assertThat(acces(sortie, "/actuator/metrics").at("/http/response/status_code").asInt()).isEqualTo(401);
    }

    @Test
    void unStockInsuffisantDonneUnAvertissementMetier(CapturedOutput sortie) throws Exception {
        mvc.perform(post("/api/produits/4/reservations").contentType(MediaType.APPLICATION_JSON)
                .content("{\"quantite\":999}")).andExpect(status().isConflict());

        var avertissement = lignes(sortie).stream()
                .filter(l -> "stock-insuffisant".equals(l.at("/event/action").asText())).findFirst().orElseThrow();
        assertThat(avertissement.at("/log/level").asText()).isEqualTo("WARN");
        assertThat(avertissement.at("/produit/id").asLong()).isEqualTo(4);
        assertThat(avertissement.at("/message").asText()).contains("Stock insuffisant pour le produit 4");
    }
}
