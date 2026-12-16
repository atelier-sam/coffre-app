import Carbon.HIToolbox
import Foundation

/// Raccourci clavier GLOBAL par `RegisterEventHotKey` (Carbon) : il marche quelle que soit l'app au
/// premier plan, SANS autorisation d'accessibilité (contrairement à une surveillance des touches par
/// `NSEvent.addGlobalMonitorForEvents`, qui l'exigerait et verrait TOUT ce que l'utilisateur tape).
///
/// Le système ne livre à l'app que la combinaison enregistrée. Tant que Coffre tourne, cette
/// combinaison n'atteint plus les autres apps.
@MainActor
public final class RaccourciGlobal {
    /// ⌃⌥⌘C. La maquette proposait ⌥⌘C, mais c'est déjà « Copier le chemin d'accès » dans Finder,
    /// l'inspecteur de Chrome et la console de Safari : un raccourci global le leur aurait volé
    /// tant que Coffre tourne (constaté par l'agent de construction le 28/09).
    public static let toucheOuvrirCoffre = UInt32(kVK_ANSI_C)
    public static let modificateursOuvrirCoffre = UInt32(controlKey | optionKey | cmdKey)

    private let touche: UInt32
    private let modificateurs: UInt32
    private let action: @MainActor () -> Void
    private var raccourci: EventHotKeyRef?
    private var gestionnaire: EventHandlerRef?
    /// Identifiant propre à CETTE instance (plusieurs raccourcis peuvent coexister, en banc surtout).
    private let identifiant: UInt32
    private static var prochainIdentifiant: UInt32 = 1

    public init(touche: UInt32, modificateurs: UInt32, action: @escaping @MainActor () -> Void) {
        self.touche = touche
        self.modificateurs = modificateurs
        self.action = action
        identifiant = Self.prochainIdentifiant
        Self.prochainIdentifiant &+= 1
    }

    public var estEnregistre: Bool { raccourci != nil }

    /// Enregistre le raccourci. Rend le statut Carbon (`noErr` en cas de succès) : une combinaison déjà
    /// prise par une autre app est REFUSÉE par le système, et l'appelant le sait.
    @discardableResult
    public func enregistrer() -> OSStatus {
        guard raccourci == nil else { return noErr }
        var type = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        let moi = Unmanaged.passUnretained(self).toOpaque()
        var s = InstallEventHandler(GetApplicationEventTarget(), { _, evenement, donnees in
            guard let evenement, let donnees else { return OSStatus(eventNotHandledErr) }
            var id = EventHotKeyID()
            let lu = GetEventParameter(evenement, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID),
                                       nil, MemoryLayout<EventHotKeyID>.size, nil, &id)
            let r = Unmanaged<RaccourciGlobal>.fromOpaque(donnees).takeUnretainedValue()
            // Les gestionnaires Carbon de la cible de l'application sont appelés sur le fil principal.
            return MainActor.assumeIsolated {
                guard lu == noErr, id.signature == RaccourciGlobal.signature, id.id == r.identifiant else {
                    return OSStatus(eventNotHandledErr)
                }
                r.action()
                return noErr
            }
        }, 1, &type, moi, &gestionnaire)
        guard s == noErr else { return s }
        let id = EventHotKeyID(signature: Self.signature, id: identifiant)
        var ref: EventHotKeyRef?
        s = RegisterEventHotKey(touche, modificateurs, id, GetApplicationEventTarget(), 0, &ref)
        guard s == noErr, let ref else {
            if let g = gestionnaire { RemoveEventHandler(g) }
            gestionnaire = nil
            return s
        }
        raccourci = ref
        return noErr
    }

    public func retirer() {
        if let r = raccourci { UnregisterEventHotKey(r) }
        raccourci = nil
        if let g = gestionnaire { RemoveEventHandler(g) }
        gestionnaire = nil
    }

    /// 'CFRE'
    static let signature: OSType = 0x4346_5245
}
